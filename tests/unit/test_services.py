"""Tests for NWP500 reservation services."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import ServiceCall
from homeassistant.exceptions import HomeAssistantError

from custom_components.nwp500.const import (
    DEFAULT_TEMPERATURE_F,
    DOMAIN,
)
from custom_components.nwp500.coordinator import (
    NWP500Data,
    NWP500DataUpdateCoordinator,
)
from custom_components.nwp500.services import (
    ATTR_DAYS,
    ATTR_DEVICE_ID,
    ATTR_ENABLED,
    ATTR_HOUR,
    ATTR_MINUTE,
    ATTR_OP_MODE,
    ATTR_PERIODS,
    ATTR_RESERVATIONS,
    ATTR_TEMPERATURE,
    SERVICE_CLEAR_RESERVATIONS,
    SERVICE_CONFIGURE_TOU,
    SERVICE_CONFIGURE_TOU_SCHEMA,
    SERVICE_DISABLE_DEMAND_RESPONSE,
    SERVICE_ENABLE_DEMAND_RESPONSE,
    SERVICE_GET_ENERGY_USAGE,
    SERVICE_GET_ENERGY_USAGE_SCHEMA,
    SERVICE_REQUEST_RESERVATIONS,
    SERVICE_REQUEST_TOU,
    SERVICE_RESET_AIR_FILTER,
    SERVICE_RESET_CONDENSER_FAULT,
    SERVICE_SET_AIR_FILTER_LIFE,
    SERVICE_SET_AIR_FILTER_LIFE_SCHEMA,
    SERVICE_SET_RECIRCULATION_MODE,
    SERVICE_SET_RESERVATION,
    SERVICE_SET_RESERVATION_SCHEMA,
    SERVICE_SET_VACATION_DAYS,
    SERVICE_SET_VACATION_DURATION,
    SERVICE_TRIGGER_RECIRCULATION,
    SERVICE_UPDATE_RESERVATIONS,
    SERVICE_UPDATE_RESERVATIONS_SCHEMA,
    _merge_reservation_entry,
    async_setup_services,
    validate_reservation_temperature,
)


def _echoed_writes(lock: asyncio.Lock | None = None) -> AsyncMock:
    """A confirmed write the device takes: it then holds the list sent.

    With `lock`, the write also checks the service holds it, so no other
    writer can change the list in between (#212).
    """

    async def write(mac_address, entries, enabled=True):
        assert lock is None or lock.locked()
        return {"reservation_use": 2 if enabled else 1, "reservation": entries}

    return AsyncMock(side_effect=write)


def stage_coordinator(mock_hass, coordinator):
    """Expose a coordinator the way a loaded config entry would.

    The integration reads coordinators off entry.runtime_data via
    hass.config_entries.async_entries(DOMAIN), so tests stage them there.
    """
    entry = MagicMock()
    entry.state = ConfigEntryState.LOADED
    entry.runtime_data = NWP500Data(coordinator)
    mock_hass.config_entries.async_entries = MagicMock(return_value=[entry])
    return entry


@pytest.fixture
def mock_hass():
    """Create a mock Home Assistant instance."""
    hass = MagicMock()
    hass.services.has_service = MagicMock(return_value=False)
    hass.services.async_register = MagicMock()
    hass.config_entries.async_entries = MagicMock(return_value=[])
    return hass


@pytest.fixture
def mock_device_registry():
    """Create a mock device registry."""
    with patch("custom_components.nwp500.dr.async_get") as mock_dr:
        registry = MagicMock()
        mock_dr.return_value = registry
        yield registry


@pytest.fixture
def mock_service_call():
    """Create a mock service call."""
    call = MagicMock(spec=ServiceCall)
    call.data = {}
    return call


class TestReservationValidator:
    """Test reservation data validation."""

    def test_validate_temperature_required(self):
        """Test temperature is required for heating modes."""
        data = {ATTR_OP_MODE: "heat_pump"}
        with pytest.raises(vol.Invalid, match="Temperature is required"):
            validate_reservation_temperature(data)

    def test_a_reservation_has_no_vacation_mode(self):
        """A reservation entry has no Vacation mode (nwp500-python 9.5.0)."""
        with pytest.raises(vol.Invalid):
            SERVICE_SET_RESERVATION_SCHEMA(
                {
                    ATTR_DEVICE_ID: "d",
                    ATTR_ENABLED: True,
                    ATTR_DAYS: ["Monday"],
                    ATTR_HOUR: 6,
                    ATTR_OP_MODE: "vacation",
                }
            )

    def test_validate_temperature_optional_for_power_off(self):
        """Test temperature is optional for power_off mode."""
        # Note: Validation doesn't set the default anymore, it's done in the handler
        data = {ATTR_OP_MODE: "power_off"}
        result = validate_reservation_temperature(data)
        assert ATTR_TEMPERATURE not in result

    def test_validate_temperature_provided(self):
        """Test provided temperature is preserved."""
        data = {ATTR_OP_MODE: "heat_pump", ATTR_TEMPERATURE: 140.0}
        result = validate_reservation_temperature(data)
        assert result[ATTR_TEMPERATURE] == 140.0


class TestReservationServices:
    """Tests for reservation service handlers."""

    @pytest.mark.asyncio
    async def test_setup_services_registers_all(self, mock_hass):
        """Test that all 23 services are registered."""
        async_setup_services(mock_hass)

        assert mock_hass.services.async_register.call_count == 23

        # Verify all expected services are registered
        registered_services = [
            call[0][1]  # Service name is second arg (after domain)
            for call in mock_hass.services.async_register.call_args_list
        ]
        assert SERVICE_SET_RESERVATION in registered_services
        assert SERVICE_UPDATE_RESERVATIONS in registered_services
        assert SERVICE_CLEAR_RESERVATIONS in registered_services
        assert SERVICE_REQUEST_RESERVATIONS in registered_services
        assert SERVICE_SET_VACATION_DAYS in registered_services
        assert SERVICE_CONFIGURE_TOU in registered_services
        assert SERVICE_REQUEST_TOU in registered_services
        assert SERVICE_ENABLE_DEMAND_RESPONSE in registered_services
        assert SERVICE_DISABLE_DEMAND_RESPONSE in registered_services
        assert SERVICE_RESET_AIR_FILTER in registered_services
        assert SERVICE_SET_RECIRCULATION_MODE in registered_services
        assert SERVICE_TRIGGER_RECIRCULATION in registered_services
        assert SERVICE_GET_ENERGY_USAGE in registered_services
        assert SERVICE_SET_VACATION_DURATION in registered_services
        assert SERVICE_SET_AIR_FILTER_LIFE in registered_services
        assert SERVICE_RESET_CONDENSER_FAULT in registered_services

    @pytest.mark.asyncio
    async def test_set_reservation_builds_entry_correctly(
        self, mock_hass, mock_device_registry
    ):
        """Test set_reservation builds a proper reservation entry."""
        import asyncio

        mock_coordinator = MagicMock(spec=NWP500DataUpdateCoordinator)

        mock_coordinator.unit_change_in_progress = False
        mock_coordinator.hass = mock_hass
        mock_coordinator.data = {"AA:BB:CC:DD:EE:FF": {}}
        mock_coordinator.device_features = {}  # Add device_features
        # A fetched-but-empty schedule. Distinct from {} (never fetched),
        # which set_reservation now refuses to write from -- see issue #104.
        mock_coordinator.reservation_schedules = {
            "AA:BB:CC:DD:EE:FF": {"reservation": []}
        }
        # set_reservation reads the device's list before every write.
        mock_coordinator.async_fetch_reservations = AsyncMock(
            return_value={"reservation": []}
        )
        mock_coordinator.reservation_lock = (
            asyncio.Lock()
        )  # Add lock for async context
        mock_coordinator.async_write_reservations = _echoed_writes()
        mock_coordinator.async_request_reservations = AsyncMock(
            return_value=True
        )
        stage_coordinator(mock_hass, mock_coordinator)

        # Setup device registry
        device_entry = MagicMock()
        device_entry.identifiers = {(DOMAIN, "AA:BB:CC:DD:EE:FF")}
        mock_device_registry.async_get = MagicMock(return_value=device_entry)

        async_setup_services(mock_hass)

        # Get the set_reservation handler
        set_reservation_handler = None
        for call in mock_hass.services.async_register.call_args_list:
            if call[0][1] == "set_reservation":
                set_reservation_handler = call[0][2]
                break

        assert set_reservation_handler is not None

        # Create service call
        call = MagicMock(spec=ServiceCall)
        call.data = {
            ATTR_DEVICE_ID: "device_123",
            ATTR_ENABLED: True,
            ATTR_DAYS: ["Monday", "Wednesday", "Friday"],
            ATTR_HOUR: 6,
            ATTR_MINUTE: 30,
            ATTR_OP_MODE: "energy_saver",
            ATTR_TEMPERATURE: 140,
        }

        # Mock build_reservation_entry in the encoding module
        with patch(
            "nwp500.encoding.build_reservation_entry",
            return_value={
                "enable": 1,
                "week": 42,
                "hour": 6,
                "min": 30,
                "mode": 3,
                "param": 120,
            },
        ) as mock_build:
            await set_reservation_handler(call)

            # Verify build_reservation_entry was called with correct args
            # Library now takes temperature (unit-agnostic) instead of temperature_f
            # When device features are not available, fallback constants are used
            mock_build.assert_called_once_with(
                enabled=True,
                days=["Monday", "Wednesday", "Friday"],
                hour=6,
                minute=30,
                mode_id=3,  # energy_saver
                temperature=140.0,  # Value directly
                temperature_min=80,  # Fallback to MIN_TEMPERATURE_F when no device features
                temperature_max=150,  # Fallback to MAX_TEMPERATURE_F when no device features
            )

            # Verify coordinator was called
            mock_coordinator.async_write_reservations.assert_called_once()

        @pytest.mark.asyncio
        async def test_set_reservation_with_device_feature_limits(
            self, mock_hass, mock_device_registry
        ):
            """Test set_reservation respects device feature min/max temperature limits."""
            mock_coordinator = MagicMock(spec=NWP500DataUpdateCoordinator)
            mock_coordinator.unit_change_in_progress = False

            mock_coordinator.hass = mock_hass

            mock_coordinator.data = {"AA:BB:CC:DD:EE:FF": {}}

            # Mock device features with actual temperature limits

        mock_features = MagicMock()
        mock_features.dhw_temperature_min = 90.0
        mock_features.dhw_temperature_max = 160.0
        mock_coordinator.device_features = {"AA:BB:CC:DD:EE:FF": mock_features}
        mock_coordinator.async_write_reservations = _echoed_writes()
        stage_coordinator(mock_hass, mock_coordinator)

        # Setup device registry
        device_entry = MagicMock()
        device_entry.identifiers = {(DOMAIN, "AA:BB:CC:DD:EE:FF")}
        mock_device_registry.async_get = MagicMock(return_value=device_entry)

        async_setup_services(mock_hass)

        # Get the set_reservation handler
        set_reservation_handler = None
        for call in mock_hass.services.async_register.call_args_list:
            if call[0][1] == "set_reservation":
                set_reservation_handler = call[0][2]
                break

        assert set_reservation_handler is not None

        # Create service call
        call = MagicMock(spec=ServiceCall)
        call.data = {
            ATTR_DEVICE_ID: "device_123",
            ATTR_ENABLED: True,
            ATTR_DAYS: ["Monday"],
            ATTR_HOUR: 12,
            ATTR_MINUTE: 0,
            ATTR_OP_MODE: "heat_pump",
            ATTR_TEMPERATURE: 130,
        }

        # Mock build_reservation_entry in the encoding module
        with patch(
            "nwp500.encoding.build_reservation_entry",
            return_value={
                "enable": 1,
                "week": 2,
                "hour": 12,
                "min": 0,
                "mode": 1,
                "param": 130,
            },
        ) as mock_build:
            await set_reservation_handler(call)

            # Verify build_reservation_entry was called with device limits
            mock_build.assert_called_once_with(
                enabled=True,
                days=["Monday"],
                hour=12,
                minute=0,
                mode_id=1,  # heat_pump
                temperature=130.0,
                temperature_min=90.0,  # from device features
                temperature_max=160.0,  # from device features
            )

            # Verify coordinator was called
            mock_coordinator.async_write_reservations.assert_called_once()

    @pytest.mark.asyncio
    async def test_set_reservation_invalid_mode_raises_error(
        self, mock_hass, mock_device_registry
    ):
        """Test set_reservation raises error for invalid mode."""
        mock_coordinator = MagicMock(spec=NWP500DataUpdateCoordinator)
        mock_coordinator.unit_change_in_progress = False
        mock_coordinator.data = {"AA:BB:CC:DD:EE:FF": {}}
        stage_coordinator(mock_hass, mock_coordinator)

        device_entry = MagicMock()
        device_entry.identifiers = {(DOMAIN, "AA:BB:CC:DD:EE:FF")}
        mock_device_registry.async_get = MagicMock(return_value=device_entry)

        async_setup_services(mock_hass)

        set_reservation_handler = None
        for call in mock_hass.services.async_register.call_args_list:
            if call[0][1] == "set_reservation":
                set_reservation_handler = call[0][2]
                break

        call = MagicMock(spec=ServiceCall)
        call.data = {
            ATTR_DEVICE_ID: "device_123",
            ATTR_ENABLED: True,
            ATTR_DAYS: ["Monday"],
            ATTR_HOUR: 6,
            ATTR_MINUTE: 0,
            ATTR_OP_MODE: "invalid_mode",
            ATTR_TEMPERATURE: 120,
        }

        with pytest.raises(HomeAssistantError, match="Invalid mode"):
            await set_reservation_handler(call)

    @pytest.mark.asyncio
    async def test_set_reservation_requires_temp_for_heating_modes(
        self, mock_hass, mock_device_registry
    ):
        """Test set_reservation requires temperature for heating modes."""
        mock_coordinator = MagicMock(spec=NWP500DataUpdateCoordinator)
        mock_coordinator.unit_change_in_progress = False
        mock_coordinator.data = {"AA:BB:CC:DD:EE:FF": {}}
        stage_coordinator(mock_hass, mock_coordinator)

        device_entry = MagicMock()
        device_entry.identifiers = {(DOMAIN, "AA:BB:CC:DD:EE:FF")}
        mock_device_registry.async_get = MagicMock(return_value=device_entry)

        async_setup_services(mock_hass)

        set_reservation_handler = None
        for call in mock_hass.services.async_register.call_args_list:
            if call[0][1] == "set_reservation":
                set_reservation_handler = call[0][2]
                break

        call = MagicMock(spec=ServiceCall)
        call.data = {
            ATTR_DEVICE_ID: "device_123",
            ATTR_ENABLED: True,
            ATTR_DAYS: ["Monday"],
            ATTR_HOUR: 6,
            ATTR_MINUTE: 0,
            ATTR_OP_MODE: "heat_pump",  # Heating mode requires temp
            # ATTR_TEMPERATURE not provided
        }

        with pytest.raises(HomeAssistantError, match="Temperature is required"):
            await set_reservation_handler(call)

    @pytest.mark.asyncio
    async def test_set_reservation_power_off_mode_uses_default_temp(
        self, mock_hass, mock_device_registry
    ):
        """Power off is entry mode 5, with the default temperature."""
        import asyncio

        from homeassistant.const import UnitOfTemperature

        mock_hass.config.units.temperature_unit = UnitOfTemperature.FAHRENHEIT

        mock_coordinator = MagicMock(spec=NWP500DataUpdateCoordinator)

        mock_coordinator.unit_change_in_progress = False
        mock_coordinator.hass = mock_hass
        mock_coordinator.data = {"AA:BB:CC:DD:EE:FF": {}}
        mock_coordinator.device_features = {}  # Add device_features
        # A fetched-but-empty schedule. Distinct from {} (never fetched),
        # which set_reservation now refuses to write from -- see issue #104.
        mock_coordinator.reservation_schedules = {
            "AA:BB:CC:DD:EE:FF": {"reservation": []}
        }
        # set_reservation reads the device's list before every write.
        mock_coordinator.async_fetch_reservations = AsyncMock(
            return_value={"reservation": []}
        )
        mock_coordinator.reservation_lock = (
            asyncio.Lock()
        )  # Add lock for async context
        mock_coordinator.async_write_reservations = _echoed_writes()
        stage_coordinator(mock_hass, mock_coordinator)

        device_entry = MagicMock()
        device_entry.identifiers = {(DOMAIN, "AA:BB:CC:DD:EE:FF")}
        mock_device_registry.async_get = MagicMock(return_value=device_entry)

        mock_coordinator.async_request_reservations = AsyncMock(
            return_value=True
        )

        async_setup_services(mock_hass)

        set_reservation_handler = None
        for call in mock_hass.services.async_register.call_args_list:
            if call[0][1] == "set_reservation":
                set_reservation_handler = call[0][2]
                break

        call = MagicMock(spec=ServiceCall)
        call.data = {
            ATTR_DEVICE_ID: "device_123",
            ATTR_ENABLED: True,
            ATTR_DAYS: ["Monday"],
            ATTR_HOUR: 6,
            ATTR_MINUTE: 0,
            ATTR_OP_MODE: "power_off",
            # ATTR_TEMPERATURE not provided
        }

        with patch("nwp500.encoding.build_reservation_entry") as mock_build:
            await set_reservation_handler(call)

            mock_build.assert_called_once()
            assert mock_build.call_args.kwargs["mode_id"] == 5
            # Verify temperature is DEFAULT_TEMPERATURE_F (since we mocked HA as Fahrenheit)
            assert (
                mock_build.call_args.kwargs["temperature"]
                == DEFAULT_TEMPERATURE_F
            )

    @pytest.mark.asyncio
    async def test_clear_reservations_sends_empty_list(
        self, mock_hass, mock_device_registry
    ):
        """Test clear_reservations sends empty reservation list."""
        mock_coordinator = MagicMock(spec=NWP500DataUpdateCoordinator)
        mock_coordinator.unit_change_in_progress = False
        mock_coordinator.data = {"AA:BB:CC:DD:EE:FF": {}}
        mock_coordinator.reservation_lock = asyncio.Lock()
        mock_coordinator.async_write_reservations = _echoed_writes(
            mock_coordinator.reservation_lock
        )
        stage_coordinator(mock_hass, mock_coordinator)

        device_entry = MagicMock()
        device_entry.identifiers = {(DOMAIN, "AA:BB:CC:DD:EE:FF")}
        mock_device_registry.async_get = MagicMock(return_value=device_entry)

        async_setup_services(mock_hass)

        clear_handler = None
        for call in mock_hass.services.async_register.call_args_list:
            if call[0][1] == "clear_reservations":
                clear_handler = call[0][2]
                break

        call = MagicMock(spec=ServiceCall)
        call.data = {ATTR_DEVICE_ID: "device_123"}

        await clear_handler(call)

        mock_coordinator.async_write_reservations.assert_called_once_with(
            "AA:BB:CC:DD:EE:FF", [], enabled=False
        )

    @pytest.mark.asyncio
    async def test_request_reservations_calls_coordinator(
        self, mock_hass, mock_device_registry
    ):
        """Test request_reservations calls coordinator method."""
        mock_coordinator = MagicMock(spec=NWP500DataUpdateCoordinator)
        mock_coordinator.unit_change_in_progress = False
        mock_coordinator.data = {"AA:BB:CC:DD:EE:FF": {}}
        mock_coordinator.async_request_reservations = AsyncMock(
            return_value=True
        )
        stage_coordinator(mock_hass, mock_coordinator)

        device_entry = MagicMock()
        device_entry.identifiers = {(DOMAIN, "AA:BB:CC:DD:EE:FF")}
        mock_device_registry.async_get = MagicMock(return_value=device_entry)

        async_setup_services(mock_hass)

        request_handler = None
        for call in mock_hass.services.async_register.call_args_list:
            if call[0][1] == "request_reservations":
                request_handler = call[0][2]
                break

        call = MagicMock(spec=ServiceCall)
        call.data = {ATTR_DEVICE_ID: "device_123"}

        await request_handler(call)

        mock_coordinator.async_request_reservations.assert_called_once_with(
            "AA:BB:CC:DD:EE:FF"
        )

    @pytest.mark.asyncio
    async def test_update_reservations_passes_list(
        self, mock_hass, mock_device_registry
    ):
        """Test update_reservations passes reservation list."""
        mock_coordinator = MagicMock(spec=NWP500DataUpdateCoordinator)
        mock_coordinator.unit_change_in_progress = False
        mock_coordinator.data = {"AA:BB:CC:DD:EE:FF": {}}
        mock_coordinator.reservation_lock = asyncio.Lock()
        mock_coordinator.async_write_reservations = _echoed_writes(
            mock_coordinator.reservation_lock
        )
        stage_coordinator(mock_hass, mock_coordinator)

        device_entry = MagicMock()
        device_entry.identifiers = {(DOMAIN, "AA:BB:CC:DD:EE:FF")}
        mock_device_registry.async_get = MagicMock(return_value=device_entry)

        async_setup_services(mock_hass)

        update_handler = None
        for call in mock_hass.services.async_register.call_args_list:
            if call[0][1] == "update_reservations":
                update_handler = call[0][2]
                break

        reservations = [
            {
                "enable": 1,
                "week": 42,
                "hour": 6,
                "min": 30,
                "mode": 3,
                "param": 120,
            }
        ]

        call = MagicMock(spec=ServiceCall)
        call.data = {
            ATTR_DEVICE_ID: "device_123",
            ATTR_RESERVATIONS: reservations,
            ATTR_ENABLED: True,
        }

        await update_handler(call)

        mock_coordinator.async_write_reservations.assert_called_once_with(
            "AA:BB:CC:DD:EE:FF", reservations, enabled=True
        )


class TestReservationWritesAreConfirmed:
    """A service call succeeds only once the device holds the list (#212)."""

    ENTRY = {"enable": 2, "week": 2, "hour": 15, "min": 34, "mode": 1}

    async def _update(
        self, mock_hass, mock_device_registry, write, entries=None
    ):
        mock_coordinator = MagicMock(spec=NWP500DataUpdateCoordinator)
        mock_coordinator.unit_change_in_progress = False
        mock_coordinator.data = {"AA:BB:CC:DD:EE:FF": {}}
        mock_coordinator.reservation_lock = asyncio.Lock()
        mock_coordinator.async_write_reservations = write
        stage_coordinator(mock_hass, mock_coordinator)
        device_entry = MagicMock()
        device_entry.identifiers = {(DOMAIN, "AA:BB:CC:DD:EE:FF")}
        mock_device_registry.async_get = MagicMock(return_value=device_entry)
        async_setup_services(mock_hass)
        handler = next(
            c[0][2]
            for c in mock_hass.services.async_register.call_args_list
            if c[0][1] == "update_reservations"
        )
        call = MagicMock(spec=ServiceCall)
        call.data = {
            ATTR_DEVICE_ID: "device_123",
            ATTR_RESERVATIONS: entries or [{**self.ENTRY, "param": 120}],
            ATTR_ENABLED: False,
        }
        await handler(call)

    @pytest.mark.asyncio
    async def test_a_list_the_device_holds_succeeds(
        self, mock_hass, mock_device_registry
    ):
        """In any order, and with keys beyond the protocol's."""
        monday = {**self.ENTRY, "param": 120}
        sunday = {**self.ENTRY, "week": 128, "hour": 6, "param": 110}
        held = {
            "reservation_use": 1,
            "reservation": [sunday, {**monday, "days": ["Monday"]}],
        }
        write = AsyncMock(return_value=held)
        await self._update(
            mock_hass, mock_device_registry, write, entries=[monday, sunday]
        )
        assert write.await_args.args[1] == [monday, sunday]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("held", "match"),
        [
            (
                # The write was lost: the device still holds its old list.
                {
                    "reservation_use": 2,
                    "reservation": [{**ENTRY, "param": 120}, {**ENTRY}],
                },
                (
                    "did not take .* holds 2 entries, with reservations "
                    "switched on"
                ),
            ),
            # Sent, but the switch did not change.
            (
                {
                    "reservation_use": 2,
                    "reservation": [{**ENTRY, "param": 120}],
                },
                "did not take",
            ),
            # Not sent, or no read came back after it.
            (None, "not confirmed"),
        ],
    )
    async def test_a_write_the_device_did_not_take_fails(
        self, mock_hass, mock_device_registry, held, match
    ):
        with pytest.raises(HomeAssistantError, match=match):
            await self._update(
                mock_hass, mock_device_registry, AsyncMock(return_value=held)
            )

    @pytest.mark.asyncio
    async def test_a_list_the_library_refuses_fails(
        self, mock_hass, mock_device_registry
    ):
        from nwp500.exceptions import RangeValidationError

        refusal = RangeValidationError(
            "param must be between 70 and 150", "param", 200, 70, 150
        )
        with pytest.raises(
            HomeAssistantError, match="was not written: param must be"
        ):
            await self._update(
                mock_hass,
                mock_device_registry,
                AsyncMock(side_effect=refusal),
            )

    @pytest.mark.asyncio
    async def test_device_not_found_raises_error(
        self, mock_hass, mock_device_registry
    ):
        """Test service raises error when device not found."""
        stage_coordinator(mock_hass, MagicMock())

        mock_device_registry.async_get = MagicMock(return_value=None)

        async_setup_services(mock_hass)

        request_handler = None
        for call in mock_hass.services.async_register.call_args_list:
            if call[0][1] == "request_reservations":
                request_handler = call[0][2]
                break

        call = MagicMock(spec=ServiceCall)
        call.data = {ATTR_DEVICE_ID: "unknown_device"}

        from homeassistant.exceptions import ServiceValidationError

        with pytest.raises(ServiceValidationError) as err:
            await request_handler(call)
        assert err.value.translation_key == "heater_not_found"
        assert err.value.translation_placeholders == {
            "target": "unknown_device"
        }


class TestTouAndVacationServices:
    """Tests for TOU schedule and vacation day services."""

    @pytest.fixture(autouse=True)
    def setup(self, mock_hass, mock_device_registry):
        """Set up common test fixtures."""
        self.mock_hass = mock_hass
        self.mock_device_registry = mock_device_registry
        self.mock_coordinator = MagicMock(spec=NWP500DataUpdateCoordinator)
        self.mock_coordinator.data = {"AA:BB:CC:DD:EE:FF": {}}
        stage_coordinator(mock_hass, self.mock_coordinator)

        device_entry = MagicMock()
        device_entry.identifiers = {(DOMAIN, "AA:BB:CC:DD:EE:FF")}
        mock_device_registry.async_get = MagicMock(return_value=device_entry)

    @pytest.mark.asyncio
    async def test_set_vacation_days_calls_coordinator(
        self, mock_hass, mock_device_registry
    ):
        """Test set_vacation_days calls coordinator with correct args."""
        self.mock_coordinator.async_send_command = AsyncMock(return_value=True)

        async_setup_services(mock_hass)

        handler = None
        for call in mock_hass.services.async_register.call_args_list:
            if call[0][1] == SERVICE_SET_VACATION_DAYS:
                handler = call[0][2]
                break

        assert handler is not None
        call = MagicMock(spec=ServiceCall)
        call.data = {ATTR_DEVICE_ID: "device_123", ATTR_DAYS: 7}
        await handler(call)

        self.mock_coordinator.async_send_command.assert_called_once_with(
            "AA:BB:CC:DD:EE:FF", "set_vacation_days", days=7
        )

    @pytest.mark.asyncio
    async def test_set_vacation_days_raises_on_failure(
        self, mock_hass, mock_device_registry
    ):
        """Test set_vacation_days raises HomeAssistantError on failure."""
        self.mock_coordinator.async_send_command = AsyncMock(return_value=False)

        async_setup_services(mock_hass)

        handler = None
        for call in mock_hass.services.async_register.call_args_list:
            if call[0][1] == SERVICE_SET_VACATION_DAYS:
                handler = call[0][2]
                break

        call = MagicMock(spec=ServiceCall)
        call.data = {ATTR_DEVICE_ID: "device_123", ATTR_DAYS: 3}
        with pytest.raises(
            HomeAssistantError, match="Failed to set vacation days"
        ):
            await handler(call)

    @pytest.mark.asyncio
    async def test_configure_tou_schedule_calls_coordinator(
        self, mock_hass, mock_device_registry
    ):
        """Test configure_tou_schedule calls coordinator with converted periods."""
        self.mock_coordinator.async_configure_tou_schedule = AsyncMock(
            return_value=True
        )

        async_setup_services(mock_hass)

        handler = None
        for call in mock_hass.services.async_register.call_args_list:
            if call[0][1] == SERVICE_CONFIGURE_TOU:
                handler = call[0][2]
                break

        assert handler is not None
        period = {
            "season": 1,
            "week": 62,
            "start_hour": 8,
            "start_minute": 0,
            "end_hour": 22,
            "end_minute": 0,
            "price_min": 10,
            "price_max": 100,
            "decimal_point": 2,
        }
        call = MagicMock(spec=ServiceCall)
        call.data = {
            ATTR_DEVICE_ID: "device_123",
            ATTR_PERIODS: [period],
            ATTR_ENABLED: True,
        }
        await handler(call)

        self.mock_coordinator.async_configure_tou_schedule.assert_called_once_with(
            "AA:BB:CC:DD:EE:FF",
            [
                {
                    "season": 1,
                    "week": 62,
                    "startHour": 8,
                    "startMinute": 0,
                    "endHour": 22,
                    "endMinute": 0,
                    "priceMin": 10,
                    "priceMax": 100,
                    "decimalPoint": 2,
                }
            ],
            enabled=True,
        )

    @pytest.mark.asyncio
    async def test_configure_tou_schedule_raises_on_failure(
        self, mock_hass, mock_device_registry
    ):
        """Test configure_tou_schedule raises HomeAssistantError on failure."""
        self.mock_coordinator.async_configure_tou_schedule = AsyncMock(
            return_value=False
        )

        async_setup_services(mock_hass)

        handler = None
        for call in mock_hass.services.async_register.call_args_list:
            if call[0][1] == SERVICE_CONFIGURE_TOU:
                handler = call[0][2]
                break

        period = {
            "season": 0,
            "week": 0,
            "start_hour": 0,
            "start_minute": 0,
            "end_hour": 1,
            "end_minute": 0,
            "price_min": 0,
            "price_max": 1,
            "decimal_point": 0,
        }
        call = MagicMock(spec=ServiceCall)
        call.data = {
            ATTR_DEVICE_ID: "device_123",
            ATTR_PERIODS: [period],
            ATTR_ENABLED: False,
        }
        with pytest.raises(HomeAssistantError, match="Failed to configure TOU"):
            await handler(call)

    @pytest.mark.asyncio
    async def test_request_tou_settings_calls_coordinator(
        self, mock_hass, mock_device_registry
    ):
        """Test request_tou_settings calls coordinator."""
        self.mock_coordinator.async_request_tou_settings = AsyncMock(
            return_value=True
        )

        async_setup_services(mock_hass)

        handler = None
        for call in mock_hass.services.async_register.call_args_list:
            if call[0][1] == SERVICE_REQUEST_TOU:
                handler = call[0][2]
                break

        assert handler is not None
        call = MagicMock(spec=ServiceCall)
        call.data = {ATTR_DEVICE_ID: "device_123"}
        await handler(call)

        self.mock_coordinator.async_request_tou_settings.assert_called_once_with(
            "AA:BB:CC:DD:EE:FF"
        )

    @pytest.mark.asyncio
    async def test_request_tou_settings_raises_on_failure(
        self, mock_hass, mock_device_registry
    ):
        """Test request_tou_settings raises HomeAssistantError on failure."""
        self.mock_coordinator.async_request_tou_settings = AsyncMock(
            return_value=False
        )

        async_setup_services(mock_hass)

        handler = None
        for call in mock_hass.services.async_register.call_args_list:
            if call[0][1] == SERVICE_REQUEST_TOU:
                handler = call[0][2]
                break

        call = MagicMock(spec=ServiceCall)
        call.data = {ATTR_DEVICE_ID: "device_123"}
        with pytest.raises(HomeAssistantError, match="Failed to request TOU"):
            await handler(call)


class TestDemandResponseAndRecirculationServices:
    """Tests for demand response and recirculation services."""

    @pytest.fixture(autouse=True)
    def setup(self, mock_hass, mock_device_registry):
        """Set up common test fixtures."""
        self.mock_hass = mock_hass
        self.mock_device_registry = mock_device_registry
        self.mock_coordinator = MagicMock(spec=NWP500DataUpdateCoordinator)
        self.mock_coordinator.data = {"AA:BB:CC:DD:EE:FF": {}}
        stage_coordinator(mock_hass, self.mock_coordinator)

        device_entry = MagicMock()
        device_entry.identifiers = {(DOMAIN, "AA:BB:CC:DD:EE:FF")}
        mock_device_registry.async_get = MagicMock(return_value=device_entry)

    @pytest.mark.asyncio
    async def test_enable_demand_response_calls_coordinator(
        self, mock_hass, mock_device_registry
    ):
        """Test enable_demand_response calls coordinator."""
        self.mock_coordinator.async_send_command = AsyncMock(return_value=True)
        async_setup_services(mock_hass)

        handler = None
        for call in mock_hass.services.async_register.call_args_list:
            if call[0][1] == SERVICE_ENABLE_DEMAND_RESPONSE:
                handler = call[0][2]
                break

        assert handler is not None
        call = MagicMock(spec=ServiceCall)
        call.data = {ATTR_DEVICE_ID: "device_123"}
        await handler(call)

        self.mock_coordinator.async_send_command.assert_called_once_with(
            "AA:BB:CC:DD:EE:FF", "enable_demand_response"
        )

    @pytest.mark.asyncio
    async def test_enable_demand_response_raises_on_failure(
        self, mock_hass, mock_device_registry
    ):
        """Test enable_demand_response raises HomeAssistantError on failure."""
        self.mock_coordinator.async_send_command = AsyncMock(return_value=False)
        async_setup_services(mock_hass)

        handler = None
        for call in mock_hass.services.async_register.call_args_list:
            if call[0][1] == SERVICE_ENABLE_DEMAND_RESPONSE:
                handler = call[0][2]
                break

        call = MagicMock(spec=ServiceCall)
        call.data = {ATTR_DEVICE_ID: "device_123"}
        with pytest.raises(
            HomeAssistantError, match="Failed to enable demand response"
        ):
            await handler(call)

    @pytest.mark.asyncio
    async def test_disable_demand_response_calls_coordinator(
        self, mock_hass, mock_device_registry
    ):
        """Test disable_demand_response calls coordinator."""
        self.mock_coordinator.async_send_command = AsyncMock(return_value=True)
        async_setup_services(mock_hass)

        handler = None
        for call in mock_hass.services.async_register.call_args_list:
            if call[0][1] == SERVICE_DISABLE_DEMAND_RESPONSE:
                handler = call[0][2]
                break

        assert handler is not None
        call = MagicMock(spec=ServiceCall)
        call.data = {ATTR_DEVICE_ID: "device_123"}
        await handler(call)

        self.mock_coordinator.async_send_command.assert_called_once_with(
            "AA:BB:CC:DD:EE:FF", "disable_demand_response"
        )

    @pytest.mark.asyncio
    async def test_disable_demand_response_raises_on_failure(
        self, mock_hass, mock_device_registry
    ):
        """Test disable_demand_response raises HomeAssistantError on failure."""
        self.mock_coordinator.async_send_command = AsyncMock(return_value=False)
        async_setup_services(mock_hass)

        handler = None
        for call in mock_hass.services.async_register.call_args_list:
            if call[0][1] == SERVICE_DISABLE_DEMAND_RESPONSE:
                handler = call[0][2]
                break

        call = MagicMock(spec=ServiceCall)
        call.data = {ATTR_DEVICE_ID: "device_123"}
        with pytest.raises(
            HomeAssistantError, match="Failed to disable demand response"
        ):
            await handler(call)

    @pytest.mark.asyncio
    async def test_reset_air_filter_calls_coordinator(
        self, mock_hass, mock_device_registry
    ):
        """Test reset_air_filter calls coordinator."""
        self.mock_coordinator.async_send_command = AsyncMock(return_value=True)
        async_setup_services(mock_hass)

        handler = None
        for call in mock_hass.services.async_register.call_args_list:
            if call[0][1] == SERVICE_RESET_AIR_FILTER:
                handler = call[0][2]
                break

        assert handler is not None
        call = MagicMock(spec=ServiceCall)
        call.data = {ATTR_DEVICE_ID: "device_123"}
        await handler(call)

        self.mock_coordinator.async_send_command.assert_called_once_with(
            "AA:BB:CC:DD:EE:FF", "reset_air_filter"
        )

    @pytest.mark.asyncio
    async def test_reset_air_filter_raises_on_failure(
        self, mock_hass, mock_device_registry
    ):
        """Test reset_air_filter raises HomeAssistantError on failure."""
        self.mock_coordinator.async_send_command = AsyncMock(return_value=False)
        async_setup_services(mock_hass)

        handler = None
        for call in mock_hass.services.async_register.call_args_list:
            if call[0][1] == SERVICE_RESET_AIR_FILTER:
                handler = call[0][2]
                break

        call = MagicMock(spec=ServiceCall)
        call.data = {ATTR_DEVICE_ID: "device_123"}
        with pytest.raises(
            HomeAssistantError, match="Failed to reset air filter"
        ):
            await handler(call)

    @pytest.mark.asyncio
    async def test_set_recirculation_mode_calls_coordinator(
        self, mock_hass, mock_device_registry
    ):
        """Test set_recirculation_mode calls coordinator with correct mode."""
        self.mock_coordinator.async_send_command = AsyncMock(return_value=True)
        async_setup_services(mock_hass)

        handler = None
        for call in mock_hass.services.async_register.call_args_list:
            if call[0][1] == SERVICE_SET_RECIRCULATION_MODE:
                handler = call[0][2]
                break

        assert handler is not None
        call = MagicMock(spec=ServiceCall)
        call.data = {ATTR_DEVICE_ID: "device_123", "mode": 2}
        await handler(call)

        self.mock_coordinator.async_send_command.assert_called_once_with(
            "AA:BB:CC:DD:EE:FF", "set_recirculation_mode", mode=2
        )

    @pytest.mark.asyncio
    async def test_set_recirculation_mode_raises_on_failure(
        self, mock_hass, mock_device_registry
    ):
        """Test set_recirculation_mode raises HomeAssistantError on failure."""
        self.mock_coordinator.async_send_command = AsyncMock(return_value=False)
        async_setup_services(mock_hass)

        handler = None
        for call in mock_hass.services.async_register.call_args_list:
            if call[0][1] == SERVICE_SET_RECIRCULATION_MODE:
                handler = call[0][2]
                break

        call = MagicMock(spec=ServiceCall)
        call.data = {ATTR_DEVICE_ID: "device_123", "mode": 1}
        with pytest.raises(
            HomeAssistantError, match="Failed to set recirculation mode"
        ):
            await handler(call)

    @pytest.mark.asyncio
    async def test_trigger_recirculation_calls_coordinator(
        self, mock_hass, mock_device_registry
    ):
        """Test trigger_recirculation calls coordinator."""
        self.mock_coordinator.async_send_command = AsyncMock(return_value=True)
        async_setup_services(mock_hass)

        handler = None
        for call in mock_hass.services.async_register.call_args_list:
            if call[0][1] == SERVICE_TRIGGER_RECIRCULATION:
                handler = call[0][2]
                break

        assert handler is not None
        call = MagicMock(spec=ServiceCall)
        call.data = {ATTR_DEVICE_ID: "device_123"}
        await handler(call)

        self.mock_coordinator.async_send_command.assert_called_once_with(
            "AA:BB:CC:DD:EE:FF", "trigger_recirculation"
        )

    @pytest.mark.asyncio
    async def test_trigger_recirculation_raises_on_failure(
        self, mock_hass, mock_device_registry
    ):
        """Test trigger_recirculation raises HomeAssistantError on failure."""
        self.mock_coordinator.async_send_command = AsyncMock(return_value=False)
        async_setup_services(mock_hass)

        handler = None
        for call in mock_hass.services.async_register.call_args_list:
            if call[0][1] == SERVICE_TRIGGER_RECIRCULATION:
                handler = call[0][2]
                break

        call = MagicMock(spec=ServiceCall)
        call.data = {ATTR_DEVICE_ID: "device_123"}
        with pytest.raises(
            HomeAssistantError, match="Failed to trigger recirculation"
        ):
            await handler(call)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("service", "data"),
        [
            (SERVICE_SET_RECIRCULATION_MODE, {"mode": 1}),
            (SERVICE_TRIGGER_RECIRCULATION, {}),
        ],
    )
    @pytest.mark.parametrize("supported", [True, False, None])
    async def test_recirculation_actions_need_the_module(
        self, mock_hass, mock_device_registry, service, data, supported
    ):
        """Refused on a heater that reports no module; else sent.

        Features not yet known (None) are let through: the device judges.
        """
        from homeassistant.exceptions import ServiceValidationError

        self.mock_coordinator.async_send_command = AsyncMock(return_value=True)
        self.mock_coordinator.supports_recirculation = MagicMock(
            return_value=supported
        )
        async_setup_services(mock_hass)
        handler = next(
            c[0][2]
            for c in mock_hass.services.async_register.call_args_list
            if c[0][1] == service
        )
        call = MagicMock(spec=ServiceCall)
        call.data = {ATTR_DEVICE_ID: "device_123", **data}

        if supported is False:
            with pytest.raises(ServiceValidationError) as err:
                await handler(call)
            assert err.value.translation_key == "no_recirculation_module"
            self.mock_coordinator.async_send_command.assert_not_called()
        else:
            await handler(call)
            self.mock_coordinator.async_send_command.assert_called_once()


class TestTOUWeekBitfieldValidation:
    """Validate the configure_tou_schedule 'week' bitfield bounds.

    The TOU 'week' field uses the same weekday bitfield as reservations --
    Sun=bit7 (128) through Sat=bit1 (2) -- so Sunday-inclusive masks and the
    every-day mask (254) must be accepted. See issue #106.
    """

    @staticmethod
    def _period(week: int) -> dict[str, int]:
        return {
            "season": 4095,
            "week": week,
            "start_hour": 0,
            "start_minute": 0,
            "end_hour": 6,
            "end_minute": 0,
            "price_min": 10,
            "price_max": 20,
            "decimal_point": 2,
        }

    @pytest.mark.parametrize(
        "week",
        [
            0,  # no days
            2,  # Saturday only (bit 1)
            128,  # Sunday only (bit 7) -- rejected before the fix
            130,  # Sunday + Saturday
            254,  # every day -- rejected before the fix
        ],
    )
    def test_accepts_valid_week_bitfields(self, week):
        """Sunday-inclusive and every-day masks must validate."""
        result = SERVICE_CONFIGURE_TOU_SCHEMA(
            {
                ATTR_DEVICE_ID: "device_123",
                ATTR_PERIODS: [self._period(week)],
            }
        )
        assert result[ATTR_PERIODS][0]["week"] == week

    @pytest.mark.parametrize("week", [-1, 255, 256])
    def test_rejects_out_of_range_week(self, week):
        """Values outside the 0-254 bitfield range are still rejected."""
        with pytest.raises(vol.Invalid):
            SERVICE_CONFIGURE_TOU_SCHEMA(
                {
                    ATTR_DEVICE_ID: "device_123",
                    ATTR_PERIODS: [self._period(week)],
                }
            )

    def test_reservation_and_tou_week_bounds_agree(self):
        """Both services share one weekday bitfield, so bounds must match."""
        reservation = {
            "enable": 2,
            "week": 254,
            "hour": 6,
            "min": 30,
            "mode": 4,
            "param": 120,
        }
        SERVICE_UPDATE_RESERVATIONS_SCHEMA(
            {
                ATTR_DEVICE_ID: "device_123",
                ATTR_RESERVATIONS: [reservation],
            }
        )
        SERVICE_CONFIGURE_TOU_SCHEMA(
            {
                ATTR_DEVICE_ID: "device_123",
                ATTR_PERIODS: [self._period(254)],
            }
        )


@pytest.mark.parametrize(
    ("mode", "accepted"),
    [(1, True), (5, True), (6, True), (0, False), (7, False)],
)
def test_update_reservations_modes(mode, accepted):
    """1-5 are entry modes; 6 passes so a held entry can be sent back.

    The library refuses a 6 the heater does not already hold.
    """
    data = {
        ATTR_DEVICE_ID: "device_123",
        ATTR_RESERVATIONS: [
            {
                "enable": 2,
                "week": 8,
                "hour": 6,
                "min": 0,
                "mode": mode,
                "param": 120,
            }
        ],
    }
    if accepted:
        SERVICE_UPDATE_RESERVATIONS_SCHEMA(data)
    else:
        with pytest.raises(vol.Invalid, match="Mode must be 1-5"):
            SERVICE_UPDATE_RESERVATIONS_SCHEMA(data)


class TestReservationMergeSemantics:
    """`set_reservation` is documented "create or update", not append.

    Before issue #104 it only appended, so repeating a call -- or programming
    a different mode at a day/time already scheduled -- accumulated
    conflicting entries with no way to update one in place.
    """

    @staticmethod
    def _entry(week=42, hour=6, minute=30, mode=3, param=120):
        return {
            "enable": 2,
            "week": week,
            "hour": hour,
            "min": minute,
            "mode": mode,
            "param": param,
        }

    def test_replaces_entry_in_the_same_slot(self):
        """Same days+time means the same reservation, so it is replaced."""
        existing = [self._entry(mode=3, param=120)]
        new = self._entry(mode=4, param=140)

        result = _merge_reservation_entry(existing, new)

        assert result == [new]

    def test_appends_when_slot_is_free(self):
        """A different day/time is a new reservation, so it is added."""
        existing = [self._entry(hour=6)]
        new = self._entry(hour=18)

        result = _merge_reservation_entry(existing, new)

        assert result == [existing[0], new]

    def test_repeated_identical_calls_do_not_accumulate(self):
        """Calling twice with the same slot leaves one entry, not two."""
        entry = self._entry()

        result = _merge_reservation_entry([], entry)
        result = _merge_reservation_entry(result, entry)
        result = _merge_reservation_entry(result, entry)

        assert result == [entry]

    def test_preserves_unrelated_entries(self):
        """Other reservations survive an update to one slot."""
        morning = self._entry(hour=6)
        evening = self._entry(hour=18)
        weekend = self._entry(week=130, hour=9)
        updated_evening = self._entry(hour=18, mode=1, param=100)

        result = _merge_reservation_entry(
            [morning, evening, weekend], updated_evening
        )

        assert morning in result
        assert weekend in result
        assert updated_evening in result
        assert evening not in result
        assert len(result) == 3

    def test_does_not_mutate_the_input_list(self):
        """The caller's list is left alone."""
        existing = [self._entry(hour=6)]
        snapshot = [dict(e) for e in existing]

        _merge_reservation_entry(existing, self._entry(hour=18))

        assert existing == snapshot


class TestSetReservationRefusesUnfetchedWrite:
    """Writing is a full-list replacement, so an empty cache must not be used.

    Before issue #104 an unfetched cache only logged a warning and then wrote
    a single-entry list, wiping every reservation on the device.
    """

    @staticmethod
    def _coordinator(mock_hass, *, fetch_result):
        import asyncio

        coordinator = MagicMock(spec=NWP500DataUpdateCoordinator)

        coordinator.unit_change_in_progress = False
        coordinator.hass = mock_hass
        coordinator.data = {"AA:BB:CC:DD:EE:FF": {}}
        coordinator.device_features = {}
        coordinator.reservation_schedules = {}  # never fetched
        coordinator.reservation_lock = asyncio.Lock()
        coordinator.async_write_reservations = _echoed_writes()
        coordinator.async_request_reservations = AsyncMock(return_value=True)
        coordinator.async_fetch_reservations = AsyncMock(
            return_value=fetch_result
        )
        return coordinator

    @staticmethod
    def _call():
        call = MagicMock(spec=ServiceCall)
        call.data = {
            ATTR_DEVICE_ID: "device_123",
            ATTR_ENABLED: True,
            ATTR_DAYS: ["Monday"],
            ATTR_HOUR: 6,
            ATTR_MINUTE: 30,
            ATTR_OP_MODE: "energy_saver",
            ATTR_TEMPERATURE: 140,
        }
        return call

    @staticmethod
    async def _handler(mock_hass):
        async_setup_services(mock_hass)
        for registered in mock_hass.services.async_register.call_args_list:
            if registered[0][1] == SERVICE_SET_RESERVATION:
                return registered[0][2]
        return None

    @pytest.mark.asyncio
    async def test_fetches_when_cache_is_empty(
        self, mock_hass, mock_device_registry
    ):
        """An unfetched cache triggers a read before the write."""
        coordinator = self._coordinator(
            mock_hass, fetch_result={"reservation": []}
        )
        stage_coordinator(mock_hass, coordinator)
        device_entry = MagicMock()
        device_entry.identifiers = {(DOMAIN, "AA:BB:CC:DD:EE:FF")}
        mock_device_registry.async_get = MagicMock(return_value=device_entry)

        handler = await self._handler(mock_hass)
        await handler(self._call())

        coordinator.async_fetch_reservations.assert_awaited_once()
        coordinator.async_write_reservations.assert_called_once()

    @pytest.mark.asyncio
    async def test_refuses_to_write_when_fetch_fails(
        self, mock_hass, mock_device_registry
    ):
        """If the schedule can't be read, nothing is written.

        This is the data-loss guard: previously a single-entry list was
        pushed as a full replacement, wiping the device's reservations.
        """
        coordinator = self._coordinator(mock_hass, fetch_result=None)
        stage_coordinator(mock_hass, coordinator)
        device_entry = MagicMock()
        device_entry.identifiers = {(DOMAIN, "AA:BB:CC:DD:EE:FF")}
        mock_device_registry.async_get = MagicMock(return_value=device_entry)

        handler = await self._handler(mock_hass)

        with pytest.raises(HomeAssistantError, match="Refusing to write"):
            await handler(self._call())

        coordinator.async_write_reservations.assert_not_called()


class TestSetReservationPreservesGlobalSwitch:
    """The device's global reservation switch is not this service's to change.

    `set_reservation`'s `enabled` field is entry-level. The schedule-wide
    switch is `reservation_use` (device bool: 2=on, 1=off), and the handler
    used to force it on with a hardcoded `enabled=True`.
    """

    @staticmethod
    def _coordinator(mock_hass, schedule):
        import asyncio

        coordinator = MagicMock(spec=NWP500DataUpdateCoordinator)

        coordinator.unit_change_in_progress = False
        coordinator.hass = mock_hass
        coordinator.data = {"AA:BB:CC:DD:EE:FF": {}}
        coordinator.device_features = {}
        coordinator.reservation_schedules = {"AA:BB:CC:DD:EE:FF": schedule}
        coordinator.reservation_lock = asyncio.Lock()
        coordinator.async_write_reservations = _echoed_writes()
        coordinator.async_request_reservations = AsyncMock(return_value=True)
        coordinator.async_fetch_reservations = AsyncMock(return_value=schedule)
        return coordinator

    async def _run(self, mock_hass, mock_device_registry, schedule):
        coordinator = self._coordinator(mock_hass, schedule)
        stage_coordinator(mock_hass, coordinator)
        device_entry = MagicMock()
        device_entry.identifiers = {(DOMAIN, "AA:BB:CC:DD:EE:FF")}
        mock_device_registry.async_get = MagicMock(return_value=device_entry)

        async_setup_services(mock_hass)
        handler = None
        for registered in mock_hass.services.async_register.call_args_list:
            if registered[0][1] == SERVICE_SET_RESERVATION:
                handler = registered[0][2]
                break

        call = MagicMock(spec=ServiceCall)
        call.data = {
            ATTR_DEVICE_ID: "device_123",
            ATTR_ENABLED: True,
            ATTR_DAYS: ["Monday"],
            ATTR_HOUR: 6,
            ATTR_MINUTE: 30,
            ATTR_OP_MODE: "energy_saver",
            ATTR_TEMPERATURE: 140,
        }
        await handler(call)
        return coordinator

    @pytest.mark.asyncio
    async def test_writes_from_a_fresh_read_not_the_cache(
        self, mock_hass, mock_device_registry
    ):
        """An entry added since the cached read (e.g. in the app) is kept."""
        cached = {"reservation": [], "reservation_use": 2}
        app_entry = {
            "enable": 2,
            "week": 2,
            "hour": 22,
            "min": 0,
            "mode": 1,
            "param": 100,
        }
        coordinator = self._coordinator(mock_hass, cached)
        coordinator.async_fetch_reservations = AsyncMock(
            return_value={"reservation": [app_entry], "reservation_use": 2}
        )
        stage_coordinator(mock_hass, coordinator)
        device_entry = MagicMock()
        device_entry.identifiers = {(DOMAIN, "AA:BB:CC:DD:EE:FF")}
        mock_device_registry.async_get = MagicMock(return_value=device_entry)
        async_setup_services(mock_hass)
        handler = next(
            r[0][2]
            for r in mock_hass.services.async_register.call_args_list
            if r[0][1] == SERVICE_SET_RESERVATION
        )
        call = MagicMock(spec=ServiceCall)
        call.data = {
            ATTR_DEVICE_ID: "device_123",
            ATTR_ENABLED: True,
            ATTR_DAYS: ["Monday"],
            ATTR_HOUR: 6,
            ATTR_MINUTE: 30,
            ATTR_OP_MODE: "energy_saver",
            ATTR_TEMPERATURE: 140,
        }
        await handler(call)

        args, kwargs = coordinator.async_write_reservations.call_args
        written = kwargs.get("reservations", args[1] if len(args) > 1 else None)
        assert app_entry in written

    @pytest.mark.asyncio
    async def test_keeps_the_switch_off_when_device_has_it_off(
        self, mock_hass, mock_device_registry
    ):
        """A disabled reservation system stays disabled."""
        coordinator = await self._run(
            mock_hass,
            mock_device_registry,
            {"reservation": [], "reservation_use": 1},
        )

        _, kwargs = coordinator.async_write_reservations.call_args
        assert kwargs["enabled"] is False

    @pytest.mark.asyncio
    async def test_keeps_the_switch_on_when_device_has_it_on(
        self, mock_hass, mock_device_registry
    ):
        """An enabled reservation system stays enabled."""
        coordinator = await self._run(
            mock_hass,
            mock_device_registry,
            {"reservation": [], "reservation_use": 2},
        )

        _, kwargs = coordinator.async_write_reservations.call_args
        assert kwargs["enabled"] is True

    @pytest.mark.asyncio
    async def test_enables_when_device_did_not_report_the_switch(
        self, mock_hass, mock_device_registry
    ):
        """With no reported value there is nothing to preserve."""
        coordinator = await self._run(
            mock_hass, mock_device_registry, {"reservation": []}
        )

        _, kwargs = coordinator.async_write_reservations.call_args
        assert kwargs["enabled"] is True


class TestEnergyUsageService:
    """The on-demand energy report.

    Unlike every other service here it answers the caller instead of acting
    on the device, so registration and the returned payload both matter.
    """

    @staticmethod
    def _handler(mock_hass):
        for call in mock_hass.services.async_register.call_args_list:
            if call[0][1] == SERVICE_GET_ENERGY_USAGE:
                return call[0][2]
        return None

    @staticmethod
    def _coordinator(mock_hass, response):
        coordinator = MagicMock(spec=NWP500DataUpdateCoordinator)
        coordinator.unit_change_in_progress = False
        coordinator.hass = mock_hass
        coordinator.data = {"AA:BB:CC:DD:EE:FF": {}}
        coordinator.async_fetch_energy_usage = AsyncMock(return_value=response)
        stage_coordinator(mock_hass, coordinator)
        return coordinator

    @pytest.mark.asyncio
    async def test_registered_as_a_response_only_service(self, mock_hass):
        """Home Assistant refuses to return data from a plain service."""
        from homeassistant.core import SupportsResponse

        async_setup_services(mock_hass)

        for call in mock_hass.services.async_register.call_args_list:
            if call[0][1] == SERVICE_GET_ENERGY_USAGE:
                assert call[1]["supports_response"] is SupportsResponse.ONLY
                break
        else:  # pragma: no cover - the assertion above should have run
            pytest.fail("get_energy_usage was not registered")

    @pytest.mark.asyncio
    async def test_returns_a_report_for_the_requested_period(
        self, mock_hass, mock_device_registry
    ):
        coordinator = self._coordinator(
            mock_hass,
            {
                "total": {"heat_pump_usage": 1000, "heat_element_usage": 0},
                "usage": [
                    {
                        "year": 2026,
                        "month": 3,
                        "data": [
                            {"heat_pump_usage": 1000, "heat_element_usage": 0}
                        ],
                    }
                ],
            },
        )
        device_entry = MagicMock()
        device_entry.identifiers = {(DOMAIN, "AA:BB:CC:DD:EE:FF")}
        mock_device_registry.async_get = MagicMock(return_value=device_entry)

        async_setup_services(mock_hass)
        handler = self._handler(mock_hass)
        assert handler is not None

        call = MagicMock(spec=ServiceCall)
        call.data = {
            ATTR_DEVICE_ID: "device_123",
            "year": 2026,
            "months": [3],
        }
        report = await handler(call)

        coordinator.async_fetch_energy_usage.assert_awaited_once_with(
            "AA:BB:CC:DD:EE:FF", 2026, [3]
        )
        assert report["total"]["heat_pump_kwh"] == 1.0
        assert report["months"][0]["days"][0]["date"] == "2026-03-01"

    @pytest.mark.asyncio
    async def test_defaults_to_the_current_month(
        self, mock_hass, mock_device_registry
    ):
        """A request naming no period means "the month I am in"."""
        from homeassistant.util import dt as dt_util

        coordinator = self._coordinator(mock_hass, {"total": {}, "usage": []})
        device_entry = MagicMock()
        device_entry.identifiers = {(DOMAIN, "AA:BB:CC:DD:EE:FF")}
        mock_device_registry.async_get = MagicMock(return_value=device_entry)

        async_setup_services(mock_hass)
        handler = self._handler(mock_hass)

        call = MagicMock(spec=ServiceCall)
        call.data = {ATTR_DEVICE_ID: "device_123"}
        await handler(call)

        today = dt_util.now()
        coordinator.async_fetch_energy_usage.assert_awaited_once_with(
            "AA:BB:CC:DD:EE:FF", today.year, [today.month]
        )

    @pytest.mark.asyncio
    async def test_a_silent_device_is_an_error_not_an_empty_report(
        self, mock_hass, mock_device_registry
    ):
        """An empty report would read as "you used nothing"."""
        self._coordinator(mock_hass, None)
        device_entry = MagicMock()
        device_entry.identifiers = {(DOMAIN, "AA:BB:CC:DD:EE:FF")}
        mock_device_registry.async_get = MagicMock(return_value=device_entry)

        async_setup_services(mock_hass)
        handler = self._handler(mock_hass)

        call = MagicMock(spec=ServiceCall)
        call.data = {ATTR_DEVICE_ID: "device_123"}

        with pytest.raises(HomeAssistantError, match="did not report"):
            await handler(call)

    def test_months_from_the_ui_picker_are_accepted(self):
        """The month dropdown submits strings, the device wants ints.

        `services.yaml` renders `months` as a multi-select, and a select
        selector's values are strings -- so the schema has to coerce them
        or every call made from the UI would be rejected.
        """
        validated = SERVICE_GET_ENERGY_USAGE_SCHEMA(
            {ATTR_DEVICE_ID: "device_123", "months": ["7", "8"]}
        )

        assert validated["months"] == [7, 8]

    def test_a_month_outside_the_calendar_is_rejected(self):
        with pytest.raises(vol.Invalid):
            SERVICE_GET_ENERGY_USAGE_SCHEMA(
                {ATTR_DEVICE_ID: "device_123", "months": [13]}
            )


class TestUnitSystemChangeGuard:
    """Temperature-bearing services must refuse mid-transition.

    Between the coordinator, the MQTT manager and the library's unit context
    being brought into line, a temperature sent now could be read in the
    wrong scale.
    """

    @staticmethod
    async def _handler_for(
        mock_hass, mock_device_registry, service_name, guard
    ):
        mock_coordinator = MagicMock(spec=NWP500DataUpdateCoordinator)
        mock_coordinator.unit_transition_guard = guard
        mock_coordinator.hass = mock_hass
        mock_coordinator.data = {"AA:BB:CC:DD:EE:FF": {}}
        mock_coordinator.async_write_reservations = _echoed_writes()
        stage_coordinator(mock_hass, mock_coordinator)

        device_entry = MagicMock()
        device_entry.identifiers = {(DOMAIN, "AA:BB:CC:DD:EE:FF")}
        mock_device_registry.async_get = MagicMock(return_value=device_entry)

        async_setup_services(mock_hass)

        for call in mock_hass.services.async_register.call_args_list:
            if call[0][1] == service_name:
                return call[0][2], mock_coordinator
        raise AssertionError(f"{service_name} was not registered")

    @pytest.mark.asyncio
    async def test_set_reservation_refuses(
        self, mock_hass, mock_device_registry, raising_unit_guard
    ):
        """set_reservation carries a temperature."""
        handler, coordinator = await self._handler_for(
            mock_hass,
            mock_device_registry,
            "set_reservation",
            raising_unit_guard,
        )

        call = MagicMock(spec=ServiceCall)
        call.data = {
            "device_id": "test_device",
            "enabled": True,
            "days": ["Monday"],
            "hour": 6,
            "minute": 0,
            "mode": "heat_pump",
            "temperature": 125,
        }

        with pytest.raises(HomeAssistantError, match="unit system change"):
            await handler(call)

    @pytest.mark.asyncio
    async def test_update_reservations_refuses(
        self, mock_hass, mock_device_registry, raising_unit_guard
    ):
        """update_reservations entries carry temperatures too.

        Only set_reservation used to check, which left the bulk write -- the
        one that replaces every entry at once -- unguarded.
        """
        handler, coordinator = await self._handler_for(
            mock_hass,
            mock_device_registry,
            "update_reservations",
            raising_unit_guard,
        )

        call = MagicMock(spec=ServiceCall)
        call.data = {
            "device_id": "test_device",
            "enabled": True,
            "reservations": [],
        }

        with pytest.raises(HomeAssistantError, match="unit system change"):
            await handler(call)

        coordinator.async_write_reservations.assert_not_called()


class TestNwp500Python940Services:
    """The controls nwp500-python 9.4.0 added, and the monthly energy query."""

    @pytest.fixture(autouse=True)
    def setup(self, mock_hass, mock_device_registry):
        """Stage one coordinator behind one device."""
        self.mock_hass = mock_hass
        self.mock_coordinator = MagicMock(spec=NWP500DataUpdateCoordinator)
        self.mock_coordinator.data = {"AA:BB:CC:DD:EE:FF": {}}
        self.mock_coordinator.async_send_command = AsyncMock(return_value=True)
        stage_coordinator(mock_hass, self.mock_coordinator)

        device_entry = MagicMock()
        device_entry.identifiers = {(DOMAIN, "AA:BB:CC:DD:EE:FF")}
        mock_device_registry.async_get = MagicMock(return_value=device_entry)

    async def _handler(self, service_name):
        async_setup_services(self.mock_hass)
        for call in self.mock_hass.services.async_register.call_args_list:
            if call[0][1] == service_name:
                return call[0][2]
        pytest.fail(f"{service_name} was not registered")

    @pytest.mark.asyncio
    async def test_set_vacation_duration_changes_only_the_day_count(self):
        """A different command from set_vacation_days: mode is untouched."""
        handler = await self._handler(SERVICE_SET_VACATION_DURATION)

        call = MagicMock(spec=ServiceCall)
        call.data = {ATTR_DEVICE_ID: "device_123", ATTR_DAYS: 12}
        await handler(call)

        self.mock_coordinator.async_send_command.assert_awaited_once_with(
            "AA:BB:CC:DD:EE:FF", "set_vacation_duration", days=12
        )

    @pytest.mark.asyncio
    async def test_set_air_filter_life_sends_the_hours(self):
        handler = await self._handler(SERVICE_SET_AIR_FILTER_LIFE)

        call = MagicMock(spec=ServiceCall)
        call.data = {ATTR_DEVICE_ID: "device_123", "hours": 3000}
        await handler(call)

        self.mock_coordinator.async_send_command.assert_awaited_once_with(
            "AA:BB:CC:DD:EE:FF", "set_air_filter_life", hours=3000
        )

    @pytest.mark.asyncio
    async def test_reset_condenser_fault_sends_the_command(self):
        handler = await self._handler(SERVICE_RESET_CONDENSER_FAULT)

        call = MagicMock(spec=ServiceCall)
        call.data = {ATTR_DEVICE_ID: "device_123"}
        await handler(call)

        self.mock_coordinator.async_send_command.assert_awaited_once_with(
            "AA:BB:CC:DD:EE:FF", "reset_condenser_fault"
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("service_name", "data", "message"),
        [
            (
                SERVICE_SET_VACATION_DURATION,
                {ATTR_DAYS: 3},
                "vacation duration",
            ),
            (SERVICE_SET_AIR_FILTER_LIFE, {"hours": 0}, "air filter life"),
            (SERVICE_RESET_CONDENSER_FAULT, {}, "condenser fault"),
        ],
    )
    async def test_a_refused_publish_is_an_error(
        self, service_name, data, message
    ):
        self.mock_coordinator.async_send_command = AsyncMock(return_value=False)
        handler = await self._handler(service_name)

        call = MagicMock(spec=ServiceCall)
        call.data = {ATTR_DEVICE_ID: "device_123", **data}

        with pytest.raises(HomeAssistantError, match=message):
            await handler(call)

    @pytest.mark.parametrize("hours", [0, 1000, 3500, 10000])
    def test_air_filter_life_accepts_what_the_app_offers(self, hours):
        """Off, or 1000-10000 in 500-hour steps -- the NaviLink app's picker."""
        validated = SERVICE_SET_AIR_FILTER_LIFE_SCHEMA(
            {ATTR_DEVICE_ID: "device_123", "hours": str(hours)}
        )

        assert validated["hours"] == hours

    @pytest.mark.parametrize("hours", [500, 1250, 10500, -1000])
    def test_air_filter_life_rejects_what_the_library_would(self, hours):
        """Validated here so a bad value is a usage error, not a device round trip."""
        with pytest.raises(vol.Invalid):
            SERVICE_SET_AIR_FILTER_LIFE_SCHEMA(
                {ATTR_DEVICE_ID: "device_123", "hours": hours}
            )

    @pytest.mark.asyncio
    async def test_energy_usage_for_whole_years_asks_the_monthly_query(self):
        """`years` selects the per-month report and drops duplicate years."""
        self.mock_coordinator.async_fetch_energy_usage_monthly = AsyncMock(
            return_value={
                "total": {"heat_pump_usage": 2000},
                "usage": [
                    {
                        "year": 2026,
                        "month": None,
                        "data": [{"heat_pump_usage": 1000}],
                    }
                ],
            }
        )
        handler = await self._handler(SERVICE_GET_ENERGY_USAGE)

        call = MagicMock(spec=ServiceCall)
        call.data = {ATTR_DEVICE_ID: "device_123", "years": [2026, 2025, 2026]}
        report = await handler(call)

        self.mock_coordinator.async_fetch_energy_usage_monthly.assert_awaited_once_with(
            "AA:BB:CC:DD:EE:FF", [2025, 2026]
        )
        assert report["lifetime_total"]["heat_pump_kwh"] == 2.0
        assert report["years"][0]["months"][0]["date"] == "2026-01"

    @pytest.mark.asyncio
    async def test_a_silent_device_is_an_error_for_the_monthly_query_too(
        self,
    ):
        self.mock_coordinator.async_fetch_energy_usage_monthly = AsyncMock(
            return_value=None
        )
        handler = await self._handler(SERVICE_GET_ENERGY_USAGE)

        call = MagicMock(spec=ServiceCall)
        call.data = {ATTR_DEVICE_ID: "device_123", "years": [2026]}

        with pytest.raises(HomeAssistantError, match="did not report"):
            await handler(call)

    def test_years_accepts_a_list_in_the_library_range(self):
        validated = SERVICE_GET_ENERGY_USAGE_SCHEMA(
            {ATTR_DEVICE_ID: "device_123", "years": ["2025", 2026]}
        )

        assert validated["years"] == [2025, 2026]

    @pytest.mark.parametrize("years", [[1999], [2100], []])
    def test_years_outside_the_library_range_are_rejected(self, years):
        with pytest.raises(vol.Invalid):
            SERVICE_GET_ENERGY_USAGE_SCHEMA(
                {ATTR_DEVICE_ID: "device_123", "years": years}
            )

    @pytest.mark.parametrize(
        "period",
        [{"year": 2026}, {"months": [3]}, {"year": 2026, "months": [3]}],
    )
    def test_years_cannot_be_combined_with_a_daily_period(self, period):
        """Asking for months and whole years at once has no single answer."""
        with pytest.raises(vol.Invalid, match="cannot be combined"):
            SERVICE_GET_ENERGY_USAGE_SCHEMA(
                {ATTR_DEVICE_ID: "device_123", "years": [2026], **period}
            )


class TestActionTargets:
    """A target's ids arrive as lists: one heater is taken as itself."""

    def test_a_target_device_is_one_device(self):
        validated = SERVICE_GET_ENERGY_USAGE_SCHEMA({"device_id": ["abc"]})
        assert validated["device_id"] == "abc"

    def test_a_target_entity_is_one_entity(self):
        validated = SERVICE_GET_ENERGY_USAGE_SCHEMA(
            {"entity_id": ["water_heater.heater"]}
        )
        assert validated["entity_id"] == "water_heater.heater"

    def test_a_plain_id_still_works(self):
        validated = SERVICE_GET_ENERGY_USAGE_SCHEMA({"device_id": "abc"})
        assert validated["device_id"] == "abc"

    @pytest.mark.parametrize("ids", [[], ["a", "b"]])
    def test_a_target_must_name_one_heater(self, ids):
        with pytest.raises(vol.Invalid, match="one water heater"):
            SERVICE_GET_ENERGY_USAGE_SCHEMA({"device_id": ids})


@pytest.mark.asyncio
async def test_an_action_for_a_heater_not_loaded_is_the_callers_mistake(
    mock_hass, mock_device_registry
):
    from homeassistant.exceptions import ServiceValidationError

    from custom_components.nwp500.services import NWP500ServiceHandler

    device = MagicMock(name_by_user=None, identifiers={("nwp500", "aabb")})
    device.name = "Garage heater"
    mock_device_registry.async_get.return_value = device
    mock_hass.config_entries.async_entries = MagicMock(return_value=[])
    call = MagicMock(spec=ServiceCall)
    call.data = {"device_id": "abc"}

    handler = NWP500ServiceHandler(mock_hass)
    with pytest.raises(ServiceValidationError) as err:
        await handler._get_coordinator_and_mac(call)

    assert err.value.translation_key == "heater_not_loaded"
    assert err.value.translation_placeholders == {"device": "Garage heater"}
