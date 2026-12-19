"""Tests for NWP500DataUpdateCoordinator."""

import asyncio
import logging
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.nwp500.const import CONF_CONTROL_ENABLED
from custom_components.nwp500.coordinator import (
    _DISCONNECTED_WARNING_SECONDS,
    NWP500DataUpdateCoordinator,
)


@pytest.fixture
def mock_entry():
    """Mock ConfigEntry."""
    entry = MagicMock()
    entry.options = {}
    entry.data = {"email": "test@example.com", "password": "password"}
    return entry


@pytest.fixture
def coordinator(mock_hass, mock_entry):
    """Create NWP500DataUpdateCoordinator instance.

    One whose MQTT devices were started, as after a set-up that connected.
    The base class is not initialised, so its shutdown is stubbed.
    """
    with (
        patch(
            "custom_components.nwp500.coordinator.DataUpdateCoordinator.__init__"
        ),
        patch(
            "custom_components.nwp500.coordinator.DataUpdateCoordinator"
            ".async_shutdown",
            AsyncMock(),
        ),
    ):
        coordinator = NWP500DataUpdateCoordinator(mock_hass, mock_entry)
        coordinator.hass = mock_hass
        coordinator.data = {}
        coordinator._mqtt_started = True
        yield coordinator


def _make_disconnected_mqtt_manager(
    last_reconnect_offset: float = -9999.0,
) -> MagicMock:
    """Return a mock mqtt_manager that reports as disconnected."""
    mgr = MagicMock()
    mgr.is_connected = False
    mgr.last_reconnect_time = time.time() + last_reconnect_offset
    mgr.force_reconnect = AsyncMock(return_value=True)
    return mgr


def test_handle_status_update_in_loop(coordinator):
    """Test that _handle_status_update_in_loop updates data and notifies listeners."""
    mac = "AA:BB:CC:DD:EE:FF"
    status = MagicMock()
    coordinator.data = {
        mac: {"device": MagicMock(), "status": None, "last_update": None}
    }
    coordinator.async_update_listeners = MagicMock()

    coordinator._handle_status_update_in_loop(mac, status)

    assert coordinator.data[mac]["status"] == status
    assert coordinator.data[mac]["last_update"] is not None
    coordinator.async_update_listeners.assert_called_once()


def test_handle_feature_update_in_loop(coordinator):
    """Test that _handle_feature_update_in_loop updates device_features."""
    mac = "AA:BB:CC:DD:EE:FF"
    feature = MagicMock()
    # Mock model_dump to avoid issues if it's called
    feature.model_dump = MagicMock(return_value={})

    coordinator._handle_feature_update_in_loop(mac, feature)

    assert coordinator.device_features[mac] == feature


def _feature_arrives(coordinator, mac: str = "AA:BB:CC:DD:EE:FF") -> MagicMock:
    device = MagicMock()
    device.device_info.mac_address = mac
    coordinator.devices = [device]
    coordinator._update_device_cache()
    coordinator._async_request_initial_tou = MagicMock(return_value="read")
    feature = MagicMock()
    feature.model_dump = MagicMock(return_value={})
    coordinator._handle_feature_update_in_loop(mac, feature)
    return device


def test_the_tou_plan_is_read_when_the_device_info_first_arrives(coordinator):
    """A device slower than setup has its plan read now, not ~20 min on."""
    device = _feature_arrives(coordinator)

    coordinator._async_request_initial_tou.assert_called_once_with(device)
    # In the background, so Home Assistant's start does not wait for it.
    coordinator.hass.async_create_task.assert_not_called()
    start = coordinator.entry.async_create_background_task
    start.assert_called_once()
    assert start.call_args.args[:2] == (coordinator.hass, "read")


def test_the_tou_plan_is_not_read_again_on_later_device_info(coordinator):
    mac = "AA:BB:CC:DD:EE:FF"
    coordinator.device_features = {mac: MagicMock()}

    _feature_arrives(coordinator, mac)

    coordinator._async_request_initial_tou.assert_not_called()


def test_a_tou_plan_already_read_is_not_read_again(coordinator):
    mac = "AA:BB:CC:DD:EE:FF"
    coordinator.tou_schedules = {mac: {"reservation": []}}

    _feature_arrives(coordinator, mac)

    coordinator._async_request_initial_tou.assert_not_called()


@pytest.mark.asyncio
async def test_async_update_data_syncs_unit_system(coordinator, mock_hass):
    """Test that _async_update_data synchronizes the unit system."""
    from homeassistant.const import UnitOfTemperature

    mock_hass.config.units.temperature_unit = UnitOfTemperature.CELSIUS
    coordinator.unit_system = "metric"
    # Set auth_client to mock to avoid _setup_clients() call which triggers network
    coordinator.auth_client = AsyncMock()

    # We need to mock the module that is imported inside the function
    with (
        patch("nwp500.unit_system.set_unit_system") as mock_set_unit_system,
        patch(
            "custom_components.nwp500.coordinator.DataUpdateCoordinator._async_update_data",
            side_effect=lambda: None,
        ),
    ):
        # We can't easily mock the super()._async_update_data() call inside the method if we don't mock the method itself
        # But we want to test the method logic.
        # Since DataUpdateCoordinator._async_update_data is not called in the implementation of NWP500DataUpdateCoordinator._async_update_data
        # (it overrides it completely without calling super), we don't need to patch it.
        pass

    with patch("nwp500.unit_system.set_unit_system") as mock_set_unit_system:
        await coordinator._async_update_data()

        mock_set_unit_system.assert_called_once_with("metric")


# ---------------------------------------------------------------------------
# MQTT disconnection handling tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_async_update_returns_cached_data_when_mqtt_disconnected(
    coordinator, mock_hass
):
    """When MQTT is not connected, cached data is returned without sending requests."""
    cached = {
        "mac1": {
            "device": MagicMock(),
            "status": MagicMock(),
            "last_update": 1.0,
        }
    }
    coordinator.data = cached
    coordinator.auth_client = AsyncMock()
    coordinator.mqtt_manager = _make_disconnected_mqtt_manager()

    mock_hass.config.units.temperature_unit = "°F"
    coordinator.unit_system = "us_customary"

    with patch("nwp500.unit_system.set_unit_system"):
        result = await coordinator._async_update_data()

    assert result == cached
    coordinator.mqtt_manager.force_reconnect.assert_not_called()


@pytest.mark.asyncio
async def test_async_update_increments_consecutive_timeouts_when_disconnected(
    coordinator, mock_hass
):
    """Each update cycle while disconnected increments _consecutive_timeouts."""
    coordinator.data = {}
    coordinator.auth_client = AsyncMock()
    coordinator.mqtt_manager = _make_disconnected_mqtt_manager()
    coordinator._consecutive_timeouts = 0

    mock_hass.config.units.temperature_unit = "°F"
    coordinator.unit_system = "us_customary"

    with patch("nwp500.unit_system.set_unit_system"):
        await coordinator._async_update_data()
        assert coordinator._consecutive_timeouts == 1

        await coordinator._async_update_data()
        assert coordinator._consecutive_timeouts == 2


@pytest.mark.asyncio
async def test_async_update_warns_once_when_disconnect_outlasts_reconnect(
    coordinator, mock_hass, caplog
):
    """A routine reconnect logs nothing above DEBUG; an outage warns once.

    The threshold is elapsed time, not update cycles: scan_interval is
    configurable from 10s to 300s, so counting cycles would mean anything
    from 40 seconds to 20 minutes.
    """
    coordinator.data = {}
    coordinator.auth_client = AsyncMock()
    coordinator.mqtt_manager = _make_disconnected_mqtt_manager()

    mock_hass.config.units.temperature_unit = "°F"
    coordinator.unit_system = "us_customary"

    def warnings():
        return [r for r in caplog.records if r.levelno >= logging.WARNING]

    clock = 1000.0

    with (
        patch("nwp500.unit_system.set_unit_system"),
        patch(
            "custom_components.nwp500.coordinator.time.monotonic",
            side_effect=lambda: clock,
        ),
        caplog.at_level(logging.DEBUG, logger="custom_components.nwp500"),
    ):
        # Inside the reconnect window, however many cycles it spans.
        await coordinator._async_update_data()
        clock += _DISCONNECTED_WARNING_SECONDS - 1
        await coordinator._async_update_data()
        assert warnings() == []

        # Past it, and staying down: one warning, not one per cycle.
        clock += 2
        for _ in range(3):
            await coordinator._async_update_data()
            clock += 30

    assert len(warnings()) == 1
    assert "disconnected for" in warnings()[0].getMessage()


@pytest.mark.asyncio
async def test_an_outage_between_two_cycles_is_never_warned_about(
    coordinator, mock_hass, caplog
):
    """The threshold is a floor checked on the poll, not a deadline.

    With a long scan interval an outage can start and end between two
    cycles. Nothing warns, by design: an outage no cycle ever observed,
    which the library's reconnect already repaired, is the noise this
    logging set out to stop reporting.
    """
    coordinator.data = {}
    coordinator.auth_client = AsyncMock()
    coordinator.mqtt_manager = _make_disconnected_mqtt_manager()
    coordinator.devices = []

    mock_hass.config.units.temperature_unit = "°F"
    coordinator.unit_system = "us_customary"

    clock = 1000.0

    with (
        patch("nwp500.unit_system.set_unit_system"),
        patch(
            "custom_components.nwp500.coordinator.time.monotonic",
            side_effect=lambda: clock,
        ),
        caplog.at_level(logging.DEBUG, logger="custom_components.nwp500"),
    ):
        # One cycle sees it down, and it is back before the next one.
        await coordinator._async_update_data()
        clock += 300.0
        coordinator.mqtt_manager.is_connected = True
        coordinator.mqtt_manager.connected_since = clock
        await coordinator._async_update_data()

    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []
    assert coordinator._disconnected_since is None


@pytest.mark.asyncio
async def test_a_second_outage_warns_again(coordinator, mock_hass, caplog):
    """The one-shot warning is per outage: reconnecting re-arms it."""
    coordinator.data = {}
    coordinator.auth_client = AsyncMock()
    coordinator.mqtt_manager = _make_disconnected_mqtt_manager()

    mock_hass.config.units.temperature_unit = "°F"
    coordinator.unit_system = "us_customary"

    clock = 1000.0

    with (
        patch("nwp500.unit_system.set_unit_system"),
        patch(
            "custom_components.nwp500.coordinator.time.monotonic",
            side_effect=lambda: clock,
        ),
        caplog.at_level(logging.DEBUG, logger="custom_components.nwp500"),
    ):
        await coordinator._async_update_data()
        clock += _DISCONNECTED_WARNING_SECONDS
        await coordinator._async_update_data()

        # Reconnect. The status request is irrelevant here; only the
        # disconnected branch being skipped matters.
        coordinator.mqtt_manager.is_connected = True
        coordinator.mqtt_manager.connected_since = clock
        coordinator.async_request_device_status = AsyncMock(return_value=True)
        coordinator.devices = []
        await coordinator._async_update_data()
        assert coordinator._disconnected_since is None
        assert coordinator._disconnect_warned is False

        # Down again, long enough to matter.
        coordinator.mqtt_manager.is_connected = False
        await coordinator._async_update_data()
        clock += _DISCONNECTED_WARNING_SECONDS
        await coordinator._async_update_data()

    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 2


@pytest.mark.asyncio
async def test_request_timeouts_do_not_trip_the_disconnect_warning(
    coordinator, mock_hass, caplog
):
    """Unrelated request timeouts must not trip the outage warning.

    _consecutive_timeouts also counts per-device request timeouts, and the
    forced-reconnect path zeroes it. Sharing it with the outage warning let
    unrelated timeouts pass the threshold, or skip past it mid-outage.
    """
    coordinator.data = {}
    coordinator.auth_client = AsyncMock()
    coordinator.mqtt_manager = _make_disconnected_mqtt_manager()
    # As if earlier request timeouts had already run the counter up.
    coordinator._consecutive_timeouts = 9

    mock_hass.config.units.temperature_unit = "°F"
    coordinator.unit_system = "us_customary"

    with (
        patch("nwp500.unit_system.set_unit_system"),
        caplog.at_level(logging.DEBUG, logger="custom_components.nwp500"),
    ):
        await coordinator._async_update_data()

    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []


@pytest.mark.asyncio
async def test_async_update_does_not_force_reconnect_while_library_disconnected(
    coordinator, mock_hass
):
    """Disconnected cycles rely on the library's internal reconnect loop."""
    coordinator.data = {}
    coordinator.auth_client = AsyncMock()
    coordinator.mqtt_manager = _make_disconnected_mqtt_manager(
        last_reconnect_offset=-9999.0
    )
    coordinator._consecutive_timeouts = 2

    mock_hass.config.units.temperature_unit = "°F"
    coordinator.unit_system = "us_customary"

    with patch("nwp500.unit_system.set_unit_system"):
        await coordinator._async_update_data()

    coordinator.mqtt_manager.force_reconnect.assert_not_called()
    assert coordinator._consecutive_timeouts == 3


@pytest.mark.asyncio
async def test_async_update_triggers_force_reconnect_after_request_timeouts(
    coordinator, mock_hass
):
    """Repeated request timeouts still trigger a forced reconnect."""
    device = MagicMock()
    device.device_info.mac_address = "aabbcc001122"
    coordinator.devices = [device]
    coordinator.data = {}
    coordinator.auth_client = AsyncMock()
    coordinator.mqtt_manager = MagicMock()
    coordinator.mqtt_manager.is_connected = True
    coordinator.mqtt_manager.connected_since = 1000.0
    coordinator._mqtt_connected_since = 1000.0
    coordinator.mqtt_manager.last_reconnect_time = time.time() - 9999.0
    coordinator.mqtt_manager.request_status = AsyncMock(
        side_effect=TimeoutError
    )
    coordinator.mqtt_manager.request_device_info = AsyncMock()
    coordinator.mqtt_manager.force_reconnect = AsyncMock(return_value=True)
    coordinator._consecutive_timeouts = 2
    coordinator._reconnect_task = None
    # The entry owns the reconnect, so an unload cancels it.
    coordinator.entry.async_create_background_task = MagicMock(
        side_effect=lambda _hass, coro, _name: asyncio.ensure_future(coro)
    )

    mock_hass.config.units.temperature_unit = "°F"
    coordinator.unit_system = "us_customary"

    with patch("nwp500.unit_system.set_unit_system"):
        await coordinator._async_update_data()
    await coordinator._reconnect_task

    coordinator.entry.async_create_background_task.assert_called_once()
    coordinator.mqtt_manager.force_reconnect.assert_awaited_once()
    assert coordinator._consecutive_timeouts == 0


@pytest.mark.asyncio
async def test_async_update_skips_force_reconnect_within_min_interval(
    coordinator, mock_hass
):
    """Rate-limited reconnection attempts skip but don't reset timeout counter."""
    device = MagicMock()
    device.device_info.mac_address = "aabbcc001122"
    coordinator.devices = [device]
    coordinator.data = {}
    coordinator.auth_client = AsyncMock()
    coordinator.mqtt_manager = MagicMock()
    coordinator.mqtt_manager.is_connected = True
    coordinator.mqtt_manager.connected_since = 1000.0
    coordinator._mqtt_connected_since = 1000.0
    coordinator.mqtt_manager.last_reconnect_time = time.time() - 5.0
    coordinator.mqtt_manager.request_status = AsyncMock(
        side_effect=TimeoutError
    )
    coordinator.mqtt_manager.request_device_info = AsyncMock()
    coordinator.mqtt_manager.force_reconnect = AsyncMock(return_value=True)
    coordinator._consecutive_timeouts = 2
    coordinator._reconnect_task = None

    mock_hass.config.units.temperature_unit = "°F"
    coordinator.unit_system = "us_customary"

    with patch("nwp500.unit_system.set_unit_system"):
        await coordinator._async_update_data()

    # Reconnection should not be attempted due to rate limiting (5s < 30s)
    coordinator.mqtt_manager.force_reconnect.assert_not_called()
    # Counter should accumulate to 3 (not reset during rate limit)
    assert coordinator._consecutive_timeouts == 3


@pytest.mark.asyncio
async def test_async_update_resets_timeouts_on_new_mqtt_connection(
    coordinator, mock_hass
):
    """A single timeout right after reconnecting should not force-reconnect.

    If the coordinator accumulated a stale consecutive-timeout count while
    disconnected, a new MQTT session (detected via a changed
    ``connected_since`` value) must reset that counter before any new
    request timeouts count toward the forced-reconnect threshold.
    """
    device = MagicMock()
    device.device_info.mac_address = "aabbcc001122"
    coordinator.devices = [device]
    coordinator.data = {}
    coordinator.auth_client = AsyncMock()

    # Simulate a prior prolonged disconnect that pushed the counter to the
    # forced-reconnect threshold, and no connection observed yet.
    coordinator._consecutive_timeouts = 3
    coordinator._mqtt_connected_since = None

    coordinator.mqtt_manager = MagicMock()
    coordinator.mqtt_manager.is_connected = True
    # New connection session established (different from what we last saw).
    coordinator.mqtt_manager.connected_since = 2000.0
    coordinator.mqtt_manager.last_reconnect_time = time.time() - 9999.0
    coordinator.mqtt_manager.request_status = AsyncMock(
        side_effect=TimeoutError
    )
    coordinator.mqtt_manager.request_device_info = AsyncMock()
    coordinator.mqtt_manager.force_reconnect = AsyncMock(return_value=True)
    coordinator._reconnect_task = None

    mock_hass.config.units.temperature_unit = "°F"
    coordinator.unit_system = "us_customary"

    with patch("nwp500.unit_system.set_unit_system"):
        await coordinator._async_update_data()

    # The stale counter should have been reset on the new connection, so a
    # single subsequent timeout leaves the count at 1, not 4, and does not
    # trigger a forced reconnect.
    coordinator.mqtt_manager.force_reconnect.assert_not_called()
    assert coordinator._consecutive_timeouts == 1
    assert coordinator._mqtt_connected_since == 2000.0


@pytest.mark.asyncio
async def test_async_update_resets_consecutive_timeouts_on_successful_request(
    coordinator, mock_hass
):
    """A successful MQTT request resets _consecutive_timeouts to 0."""
    device = MagicMock()
    device.device_info.mac_address = "aabbcc001122"
    coordinator.devices = [device]
    coordinator.data = {}
    coordinator.auth_client = AsyncMock()
    coordinator._consecutive_timeouts = 5

    mock_mqtt = MagicMock()
    mock_mqtt.is_connected = True
    mock_mqtt.request_status = AsyncMock(return_value=True)
    mock_mqtt.request_device_info = AsyncMock()
    mock_mqtt.connected_since = 1000.0
    coordinator.mqtt_manager = mock_mqtt
    # Pin the session marker so the "MQTT reconnected" reset earlier in the
    # method does not fire. Without this the counter is already zero before
    # the request loop runs, and this test passes for the wrong reason.
    coordinator._mqtt_connected_since = 1000.0

    mock_hass.config.units.temperature_unit = "°F"
    coordinator.unit_system = "us_customary"

    with patch("nwp500.unit_system.set_unit_system"):
        await coordinator._async_update_data()

    assert coordinator._consecutive_timeouts == 0


@pytest.mark.asyncio
async def test_async_update_starts_reauth_after_library_reconnect_failure(
    coordinator, mock_hass
):
    """Library reconnection_failed is surfaced through UpdateFailed + reauth."""
    coordinator.auth_client = AsyncMock()
    coordinator.mqtt_manager = _make_disconnected_mqtt_manager()
    coordinator.entry.async_start_reauth = MagicMock()
    coordinator._mqtt_reconnection_failed_attempts = 4

    mock_hass.config.units.temperature_unit = "°F"
    coordinator.unit_system = "us_customary"

    with (
        patch("nwp500.unit_system.set_unit_system"),
        pytest.raises(UpdateFailed),
    ):
        await coordinator._async_update_data()

    coordinator.entry.async_start_reauth.assert_called_once_with(mock_hass)
    assert coordinator._mqtt_reconnection_failed_attempts is None


# ---------------------------------------------------------------------------
# Device-routed commands
#
# async_control_device, async_send_command, async_request_reservations and
# the rest share the same guard shape: no MQTT manager or an unknown MAC must
# fail closed rather than raise. async_write_reservations is tested below.
# ---------------------------------------------------------------------------


def _connected_mqtt_manager() -> MagicMock:
    mgr = MagicMock()
    mgr.is_connected = True
    mgr.send_command = AsyncMock(return_value=True)
    mgr.request_device_info = AsyncMock()
    return mgr


def _device(mac: str) -> MagicMock:
    device = MagicMock()
    device.device_info.mac_address = mac
    return device


MAC = "AA:BB:CC:DD:EE:FF"


def _api_client(tou_info: dict | None = None) -> MagicMock:
    """A mock REST client whose TOU read returns a TOUInfo-shaped dump."""
    api = MagicMock()
    dump = MagicMock()
    dump.model_dump.return_value = tou_info or {
        "name": "EV Rate A",
        "utility": "PG&E",
        "zip_code": 94103,
        "schedule": [],
    }
    api.get_tou_info = AsyncMock(return_value=dump)
    return api


@pytest.fixture
def wired(coordinator):
    """A coordinator with one known device and a connected MQTT manager."""
    coordinator.mqtt_manager = _connected_mqtt_manager()
    coordinator.api_client = _api_client()
    device = _device(MAC)
    device.device_info.additional_value = "ADDL"
    coordinator.devices = [device]
    coordinator._update_device_cache()
    return coordinator


@pytest.mark.parametrize(
    ("method", "args"),
    [
        ("async_control_device", (MAC, "set_power")),
        ("async_send_command", (MAC, "set_power")),
        ("async_request_reservations", (MAC,)),
        ("async_configure_tou_schedule", (MAC, [])),
    ],
)
@pytest.mark.asyncio
async def test_commands_fail_closed_without_mqtt(wired, method, args):
    """Every device command refuses rather than raising when MQTT is absent.

    Uses a coordinator that *does* know the device, so the MQTT guard is the
    only thing that can produce False here -- otherwise the unknown-device
    guard would mask its removal.
    """
    wired.mqtt_manager = None

    assert await getattr(wired, method)(*args) is False


@pytest.mark.parametrize(
    ("method", "args"),
    [
        ("async_control_device", ("99:99:99:99:99:99", "set_power")),
        ("async_send_command", ("99:99:99:99:99:99", "set_power")),
        ("async_request_reservations", ("99:99:99:99:99:99",)),
        ("async_configure_tou_schedule", ("99:99:99:99:99:99", [])),
        ("async_request_tou_settings", ("99:99:99:99:99:99",)),
    ],
)
@pytest.mark.asyncio
async def test_commands_fail_closed_for_unknown_device(wired, method, args):
    """An unrecognised MAC never reaches the MQTT layer."""
    assert await getattr(wired, method)(*args) is False
    wired.mqtt_manager.send_command.assert_not_called()


@pytest.mark.asyncio
async def test_control_device_delegates_kwargs(wired):
    """Control arguments are forwarded verbatim to the MQTT manager."""
    assert await wired.async_control_device(MAC, "set_power", power_on=True)

    wired.mqtt_manager.send_command.assert_awaited_once_with(
        wired._devices_by_mac[MAC], "set_power", power_on=True
    )


@pytest.mark.asyncio
async def test_send_command_delegates_kwargs(wired):
    """async_send_command forwards the command name and arguments."""
    assert await wired.async_send_command(MAC, "reset_air_filter", extra=1)

    wired.mqtt_manager.send_command.assert_awaited_once_with(
        wired._devices_by_mac[MAC], "reset_air_filter", extra=1
    )


CONFIRMED = "custom_components.nwp500.coordinator.update_reservations_confirmed"
ENTRY = {"enable": 2, "week": 8, "hour": 10, "min": 29, "mode": 1, "param": 121}


@pytest.mark.asyncio
async def test_a_confirmed_write_updates_the_stored_list(wired):
    """An echo of the list sent: the stored copy is that list (#212)."""
    wired.reservation_schedules[MAC] = {
        "reservation_use": 1,
        "reservation": [],
        "other": "kept",
    }
    wired.async_fetch_reservations = AsyncMock()
    with patch(CONFIRMED, AsyncMock(return_value=MagicMock())) as confirmed:
        held = await wired.async_write_reservations(MAC, [ENTRY], enabled=True)

    args, kwargs = confirmed.await_args
    assert args[0] is wired.mqtt_manager.mqtt_client
    assert args[1] is wired._devices_by_mac[MAC]
    assert args[2] == [ENTRY]
    assert kwargs == {"enabled": True, "kept": []}
    assert held == {
        "reservation_use": 2,
        "reservation": [ENTRY],
        "other": "kept",
    }
    assert wired.reservation_schedules[MAC] == held
    wired.async_fetch_reservations.assert_not_awaited()


@pytest.mark.asyncio
async def test_entries_sent_back_as_read_are_kept(wired):
    """A held entry sent unchanged is `kept`, so its mode is not re-checked."""
    old = {**ENTRY, "hour": 6, "mode": 6}
    wired.reservation_schedules[MAC] = {
        "reservation_use": 2,
        "reservation": [{**old, "days": ["Wed"]}],
    }
    with patch(CONFIRMED, AsyncMock(return_value=MagicMock())) as confirmed:
        await wired.async_write_reservations(MAC, [ENTRY, old])

    assert confirmed.await_args.kwargs["kept"] == [2]


@pytest.mark.asyncio
async def test_without_an_echo_a_fresh_read_says_what_the_device_holds(wired):
    """The write may have landed without an echo, or been lost."""
    read = {"reservation_use": 1, "reservation": []}
    wired.async_fetch_reservations = AsyncMock(return_value=read)
    with patch(CONFIRMED, AsyncMock(return_value=None)):
        held = await wired.async_write_reservations(MAC, [ENTRY], enabled=False)

    assert held is read
    wired.async_fetch_reservations.assert_awaited_once_with(MAC)


@pytest.mark.asyncio
async def test_an_echo_on_the_device_topic_confirms_the_write(wired):
    """The library sees only the client topic; the coordinator sees both."""
    wired.async_update_listeners = MagicMock()
    wired.async_fetch_reservations = AsyncMock()
    echoed = {
        "reservation_use": 2,
        "reservation": [{**ENTRY, "days": ["Wednesday"], "time": "10:29"}],
    }

    async def lost_on_the_client_topic(*args, **kwargs):
        # A stale list first, then the echo, both from the device topic.
        wired._handle_reservation_update_in_loop(
            MAC, {"reservation_use": 2, "reservation": []}
        )
        wired._handle_reservation_update_in_loop(MAC, echoed)
        return None

    with patch(CONFIRMED, AsyncMock(side_effect=lost_on_the_client_topic)):
        held = await wired.async_write_reservations(MAC, [ENTRY], enabled=True)

    assert held is echoed
    wired.async_fetch_reservations.assert_not_awaited()
    assert MAC not in wired._reservation_echoes


@pytest.mark.asyncio
async def test_a_reordered_echo_on_the_device_topic_confirms_the_write(wired):
    """The device may report the entries in another order."""
    wired.async_update_listeners = MagicMock()
    wired.async_fetch_reservations = AsyncMock()
    later = {**ENTRY, "hour": 11}
    echoed = {"reservation_use": 2, "reservation": [later, ENTRY]}

    async def echoed_on_the_device_topic(*args, **kwargs):
        wired._handle_reservation_update_in_loop(MAC, echoed)
        return None

    with patch(CONFIRMED, AsyncMock(side_effect=echoed_on_the_device_topic)):
        held = await wired.async_write_reservations(
            MAC, [ENTRY, later], enabled=True
        )

    assert held is echoed
    wired.async_fetch_reservations.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_write_without_a_session_or_device_sends_nothing(wired):
    with patch(CONFIRMED, AsyncMock()) as confirmed:
        assert await wired.async_write_reservations("99:99", [ENTRY]) is None
        wired.mqtt_manager = None
        assert await wired.async_write_reservations(MAC, [ENTRY]) is None
    confirmed.assert_not_awaited()


# ---------------------------------------------------------------------------
# TOU commands additionally require a controller serial from device info
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "method", ["async_configure_tou_schedule", "async_request_tou_settings"]
)
@pytest.mark.asyncio
async def test_tou_refuses_before_device_info_arrives(wired, method):
    """Without device features there is no controller serial, so no command."""
    wired.device_features.clear()

    args = (MAC, []) if "configure" in method else (MAC,)
    assert await getattr(wired, method)(*args) is False
    wired.mqtt_manager.send_command.assert_not_called()
    wired.api_client.get_tou_info.assert_not_called()


@pytest.mark.parametrize(
    "method", ["async_configure_tou_schedule", "async_request_tou_settings"]
)
@pytest.mark.asyncio
async def test_tou_refuses_when_serial_is_blank(wired, method):
    """Features that carry an empty serial are treated as not-yet-known."""
    features = MagicMock()
    features.controller_serial_number = ""
    wired.device_features[MAC] = features

    args = (MAC, []) if "configure" in method else (MAC,)
    assert await getattr(wired, method)(*args) is False
    wired.mqtt_manager.send_command.assert_not_called()
    wired.api_client.get_tou_info.assert_not_called()


@pytest.mark.asyncio
async def test_configure_tou_sends_serial_periods_and_flag(wired):
    """A known serial is attached to the TOU configuration command."""
    features = MagicMock()
    features.controller_serial_number = "CTRL-123"
    wired.device_features[MAC] = features
    periods = [{"start": 0, "end": 6}]

    assert await wired.async_configure_tou_schedule(MAC, periods, enabled=True)

    wired.mqtt_manager.send_command.assert_awaited_once_with(
        wired._devices_by_mac[MAC],
        "configure_tou_schedule",
        controller_serial_number="CTRL-123",
        periods=periods,
        enabled=True,
    )


@pytest.mark.asyncio
async def test_request_tou_settings_fails_closed_without_api_client(wired):
    """The TOU read is REST, so it refuses when the API client is absent."""
    wired.api_client = None
    features = MagicMock()
    features.controller_serial_number = "CTRL-123"
    wired.device_features[MAC] = features

    assert await wired.async_request_tou_settings(MAC) is False


@pytest.mark.asyncio
async def test_request_tou_settings_reads_over_rest(wired, mock_hass):
    """The plan is read over REST and published like an MQTT reply.

    The device answers no MQTT read for its TOU schedule, so the plan comes
    from `/device/tou`, keyed by the controller serial number.
    """
    features = MagicMock()
    features.controller_serial_number = "CTRL-123"
    wired.device_features[MAC] = features
    wired.api_client = _api_client(
        {
            "name": "EV Rate A",
            "utility": "PG&E",
            "zip_code": 94103,
            "schedule": [
                {
                    "season": 3087,
                    "intervals": [
                        {
                            "week": 124,
                            "startHour": 0,
                            "startMinute": 0,
                            "endHour": 6,
                            "endMinute": 59,
                            "priceMin": 31794,
                            "priceMax": 31794,
                            "decimalPoint": 5,
                        }
                    ],
                }
            ],
        }
    )
    status = MagicMock()
    status.tou_status = 1
    wired.data = {MAC: {"status": status}}
    wired.async_update_listeners = MagicMock()

    assert await wired.async_request_tou_settings(MAC)

    wired.api_client.get_tou_info.assert_awaited_once_with(
        mac_address=MAC,
        additional_value="ADDL",
        controller_id="CTRL-123",
    )
    wired.mqtt_manager.send_command.assert_not_called()

    stored = wired.tou_schedules[MAC]
    assert stored["name"] == "EV Rate A"
    assert stored["enabled"] is True
    assert stored["reservation"] == [
        {
            "season": 3087,
            "week": 124,
            "start_hour": 0,
            "start_min": 0,
            "end_hour": 6,
            "end_min": 59,
            "price_min": 31794,
            "price_max": 31794,
            "decimal_point": 5,
            "start_time": "00:00",
            "end_time": "06:59",
            "decoded_price_min": 0.31794,
            "decoded_price_max": 0.31794,
        }
    ]
    mock_hass.bus.async_fire.assert_called_once_with(
        "nwp500_tou_updated", {"mac_address": MAC, "tou_data": stored}
    )


@pytest.mark.asyncio
async def test_request_tou_settings_survives_a_malformed_plan(wired):
    """The library leaves each interval a raw dict, unvalidated.

    A non-numeric protocol value therefore reaches the conversion. Left to
    escape it would fail the whole update cycle through the periodic
    refresh, which catches only transport errors.
    """
    features = MagicMock()
    features.controller_serial_number = "CTRL-123"
    wired.device_features[MAC] = features
    wired.api_client = _api_client(
        {
            "schedule": [
                {
                    "season": 3087,
                    "intervals": [{"startHour": "not-a-number"}],
                }
            ]
        }
    )

    assert await wired.async_request_tou_settings(MAC) is False
    assert MAC not in wired.tou_schedules


@pytest.mark.asyncio
async def test_request_tou_settings_reports_a_failed_read(wired):
    """A REST failure is reported, not raised, and stores nothing."""
    features = MagicMock()
    features.controller_serial_number = "CTRL-123"
    wired.device_features[MAC] = features
    wired.api_client.get_tou_info = AsyncMock(side_effect=TimeoutError)

    assert await wired.async_request_tou_settings(MAC) is False
    assert MAC not in wired.tou_schedules


# ---------------------------------------------------------------------------
# async_fetch_reservations
#
# set_reservation does a read-modify-write against a full-list replacement,
# so a stale or empty read is a correctness hazard, not just a slow path.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fetch_reservations_returns_the_devices_reply(coordinator):
    """The value delivered over MQTT is handed back to the caller."""
    coordinator.async_update_listeners = MagicMock()
    response = {"reservation_use": 1, "reservation": [{"hour": 6}]}

    async def reply(mac):
        # Stand in for the device answering over MQTT.
        coordinator._handle_reservation_update_in_loop(mac, response)
        return True

    coordinator.async_request_reservations = AsyncMock(side_effect=reply)

    assert await coordinator.async_fetch_reservations(MAC) == response
    # The waiter must not be left behind once it has been satisfied.
    assert MAC not in coordinator._reservation_waiters


@pytest.mark.asyncio
async def test_fetch_reservations_returns_none_when_request_fails(
    coordinator,
):
    """A publish failure short-circuits instead of waiting out the timeout."""
    coordinator.async_request_reservations = AsyncMock(return_value=False)

    # The deadline is the assertion: the default 10s wait must never be
    # entered when the request could not be published at all.
    async with asyncio.timeout(1):
        assert await coordinator.async_fetch_reservations(MAC) is None
    assert MAC not in coordinator._reservation_waiters


@pytest.mark.asyncio
async def test_fetch_reservations_times_out_and_cleans_up(coordinator):
    """A silent device yields None, and leaves no waiter behind."""
    coordinator.async_request_reservations = AsyncMock(return_value=True)

    assert await coordinator.async_fetch_reservations(MAC, timeout=0.01) is None
    assert MAC not in coordinator._reservation_waiters
    # Asked three times before giving up.
    assert coordinator.async_request_reservations.await_count == 3


@pytest.mark.asyncio
async def test_fetch_reservations_asks_again_when_no_reply_comes(coordinator):
    """A request the device does not answer is followed by another."""
    coordinator.async_update_listeners = MagicMock()
    response = {"reservation_use": 2, "reservation": [{"hour": 6}]}
    asked = 0

    async def reply_to_the_second(mac):
        nonlocal asked
        asked += 1
        if asked == 2:
            coordinator._handle_reservation_update_in_loop(mac, response)
        return True

    coordinator.async_request_reservations = AsyncMock(
        side_effect=reply_to_the_second
    )

    assert (
        await coordinator.async_fetch_reservations(MAC, timeout=0.01)
        == response
    )
    assert asked == 2
    assert MAC not in coordinator._reservation_waiters


@pytest.mark.asyncio
async def test_fetch_reservations_removes_only_its_own_waiter(coordinator):
    """Concurrent fetches for one device do not clear each other's waiters."""
    coordinator.async_request_reservations = AsyncMock(return_value=True)

    other: asyncio.Future = asyncio.get_running_loop().create_future()
    coordinator._reservation_waiters._waiting[MAC] = [other]

    assert await coordinator.async_fetch_reservations(MAC, timeout=0.01) is None

    # The unrelated waiter survives; only the timed-out one was removed.
    assert coordinator._reservation_waiters._waiting[MAC] == [other]


# ---------------------------------------------------------------------------
# Reservation / TOU push handlers
# ---------------------------------------------------------------------------


def test_reservation_update_caches_wakes_waiters_and_fires_event(
    coordinator, mock_hass
):
    """A pushed schedule is cached, released to waiters, and announced."""
    coordinator.async_update_listeners = MagicMock()
    loop = asyncio.new_event_loop()
    try:
        waiter: asyncio.Future = loop.create_future()
        coordinator._reservation_waiters._waiting[MAC] = [waiter]
        response = {"reservation_use": 1, "reservation": [{"hour": 6}]}

        coordinator._handle_reservation_update_in_loop(MAC, response)

        assert coordinator.reservation_schedules[MAC] == response
        assert waiter.result() == response
        mock_hass.bus.async_fire.assert_called_once_with(
            "nwp500_reservations_updated",
            {
                "mac_address": MAC,
                "reservation_use": 1,
                "reservations": [{"hour": 6}],
            },
        )
        coordinator.async_update_listeners.assert_called_once()
    finally:
        loop.close()


def test_reservation_update_skips_an_already_resolved_waiter(
    coordinator, mock_hass
):
    """A waiter resolved by an earlier reply is not set twice."""
    coordinator.async_update_listeners = MagicMock()
    loop = asyncio.new_event_loop()
    try:
        waiter: asyncio.Future = loop.create_future()
        waiter.set_result({"first": True})
        coordinator._reservation_waiters._waiting[MAC] = [waiter]

        coordinator._handle_reservation_update_in_loop(MAC, {"second": True})

        assert waiter.result() == {"first": True}
        # Without the guard, set_result would raise InvalidStateError, which
        # the handler's broad except would swallow -- silently skipping the
        # event and the listener notification below. Assert it got past them.
        mock_hass.bus.async_fire.assert_called_once()
        coordinator.async_update_listeners.assert_called_once()
    finally:
        loop.close()


def test_reservation_update_swallows_handler_errors(coordinator, mock_hass):
    """A push handler must never propagate into the MQTT callback thread."""
    coordinator.async_update_listeners = MagicMock(
        side_effect=RuntimeError("listener exploded")
    )

    coordinator._handle_reservation_update_in_loop(MAC, {"reservation": []})

    assert coordinator.reservation_schedules[MAC] == {"reservation": []}


def test_tou_update_caches_and_fires_event(coordinator, mock_hass):
    """A pushed TOU schedule is cached and announced on the bus."""
    coordinator.async_update_listeners = MagicMock()
    response = {"tou_use": 1}

    coordinator._handle_tou_update_in_loop(MAC, response)

    assert coordinator.tou_schedules[MAC] == response
    mock_hass.bus.async_fire.assert_called_once_with(
        "nwp500_tou_updated", {"mac_address": MAC, "tou_data": response}
    )
    coordinator.async_update_listeners.assert_called_once()


def test_tou_update_swallows_handler_errors(coordinator, mock_hass):
    """TOU push handling is likewise isolated from callback-thread failures."""
    coordinator.async_update_listeners = MagicMock(
        side_effect=RuntimeError("listener exploded")
    )

    coordinator._handle_tou_update_in_loop(MAC, {"tou_use": 1})

    assert coordinator.tou_schedules[MAC] == {"tou_use": 1}


# ---------------------------------------------------------------------------
# async_shutdown
#
# async_setup_entry calls this on a coordinator whose first refresh raised, so
# it must cope with a half-built object as readily as a fully wired one.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_shutdown_is_safe_on_a_coordinator_that_never_started(
    coordinator,
):
    """Nothing was wired up, so shutdown must be a no-op rather than a crash.

    This is the path async_setup_entry takes when the very first refresh
    fails before any client exists.
    """
    coordinator.mqtt_manager = None
    coordinator.auth_client = None
    coordinator._reconnect_task = None

    await coordinator.async_shutdown()

    assert coordinator.api_client is None


@pytest.mark.asyncio
async def test_shutdown_releases_clients_and_caches(coordinator):
    """A fully wired coordinator drops every connection and cached mapping."""
    mqtt = MagicMock()
    mqtt.disconnect = AsyncMock()
    auth = MagicMock()
    auth.close = AsyncMock()
    coordinator.mqtt_manager = mqtt
    coordinator.auth_client = auth
    coordinator.api_client = MagicMock()
    coordinator.device_features[MAC] = MagicMock()
    coordinator.reservation_schedules[MAC] = {}
    coordinator.tou_schedules[MAC] = {}

    await coordinator.async_shutdown()

    mqtt.disconnect.assert_awaited_once()
    auth.close.assert_awaited_once()
    assert coordinator.mqtt_manager is None
    assert coordinator.auth_client is None
    assert coordinator.api_client is None
    assert coordinator.device_features == {}
    assert coordinator.reservation_schedules == {}
    assert coordinator.tou_schedules == {}


@pytest.mark.asyncio
async def test_shutdown_cancels_a_pending_reconnect(coordinator):
    """A reconnect in flight is cancelled and awaited, not abandoned."""
    started = asyncio.Event()

    async def never_finishes():
        started.set()
        await asyncio.sleep(3600)

    task = asyncio.create_task(never_finishes())
    await started.wait()
    coordinator._reconnect_task = task
    coordinator.mqtt_manager = None
    coordinator.auth_client = None

    await coordinator.async_shutdown()

    assert task.cancelled()


@pytest.mark.asyncio
async def test_shutdown_leaves_a_finished_reconnect_alone(coordinator):
    """An already-completed reconnect task is not re-awaited."""

    async def done_immediately():
        return None

    task = asyncio.create_task(done_immediately())
    await task
    coordinator._reconnect_task = task
    coordinator.mqtt_manager = None
    coordinator.auth_client = None

    await coordinator.async_shutdown()

    assert not task.cancelled()


@pytest.mark.asyncio
async def test_shutdown_tolerates_a_failing_auth_close(coordinator):
    """A broken auth session must not block the rest of the teardown."""
    coordinator.mqtt_manager = None
    coordinator.auth_client = MagicMock()
    coordinator.auth_client.close = AsyncMock(side_effect=OSError("socket"))
    coordinator.device_features[MAC] = MagicMock()

    await coordinator.async_shutdown()

    assert coordinator.auth_client is None
    assert coordinator.device_features == {}


# ---------------------------------------------------------------------------
# Token persistence
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_save_tokens_does_nothing_without_an_auth_client(
    coordinator, mock_hass
):
    """There is nothing to persist before authentication has happened."""
    coordinator.auth_client = None

    await coordinator._save_tokens()

    mock_hass.config_entries.async_update_entry.assert_not_called()


@pytest.mark.asyncio
async def test_save_tokens_does_nothing_when_client_holds_no_tokens(
    coordinator, mock_hass
):
    """A client that never obtained tokens must not blank out stored ones."""
    coordinator.auth_client = MagicMock()
    coordinator.auth_client.current_tokens = None

    await coordinator._save_tokens()

    mock_hass.config_entries.async_update_entry.assert_not_called()


@pytest.mark.asyncio
async def test_save_tokens_merges_into_existing_entry_data(
    coordinator, mock_hass, mock_entry
):
    """Credentials already in the entry survive the token write."""
    from custom_components.nwp500.const import CONF_TOKEN_DATA

    tokens = MagicMock()
    tokens.to_dict.return_value = {"access_token": "abc"}
    tokens.expires_at = "2026-01-01T00:00:00Z"
    coordinator.auth_client = MagicMock()
    coordinator.auth_client.current_tokens = tokens

    await coordinator._save_tokens()

    _entry, kwargs = (
        mock_hass.config_entries.async_update_entry.call_args[0],
        mock_hass.config_entries.async_update_entry.call_args[1],
    )
    assert kwargs["data"][CONF_TOKEN_DATA] == {"access_token": "abc"}
    # Existing credentials are preserved, not replaced.
    assert kwargs["data"]["email"] == mock_entry.data["email"]
    assert kwargs["data"]["password"] == mock_entry.data["password"]


# ---------------------------------------------------------------------------
# Unit system changes
#
# A half-applied change would mix Celsius and Fahrenheit readings in a water
# heater, so the cache clear matters more than the bookkeeping around it.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_unit_change_clears_every_cache_holding_scaled_values(
    coordinator,
):
    """Cached readings captured in the old scale are discarded outright."""
    coordinator.unit_system = "metric"
    coordinator.mqtt_manager = MagicMock()
    coordinator.data = {MAC: {"status": MagicMock()}}
    coordinator.device_features[MAC] = MagicMock()

    await coordinator._atomic_unit_system_change("us_customary")

    assert coordinator.unit_system == "us_customary"
    assert coordinator.mqtt_manager.unit_system == "us_customary"
    assert coordinator.data == {}
    assert coordinator.device_features == {}
    assert coordinator._unit_change_in_progress is False


@pytest.mark.asyncio
async def test_unit_change_works_without_an_mqtt_manager(coordinator):
    """A change applied before MQTT exists still updates the coordinator."""
    coordinator.mqtt_manager = None
    coordinator.data = None

    await coordinator._atomic_unit_system_change("metric")

    assert coordinator.unit_system == "metric"
    assert coordinator._unit_change_in_progress is False


@pytest.mark.asyncio
async def test_unit_change_clears_its_flag_even_when_it_fails(coordinator):
    """A stuck in-progress flag would wedge every later update."""
    coordinator.mqtt_manager = MagicMock()
    coordinator.device_features = MagicMock()
    coordinator.device_features.clear.side_effect = RuntimeError("boom")
    coordinator.data = {}

    with pytest.raises(RuntimeError):
        await coordinator._atomic_unit_system_change("metric")

    assert coordinator._unit_change_in_progress is False


# ---------------------------------------------------------------------------
# Diagnostic accessors and small helpers
# ---------------------------------------------------------------------------


def test_performance_stats_before_any_update(coordinator):
    """A fresh coordinator reports zeros rather than dividing by zero."""
    assert coordinator.get_performance_stats() == {
        "update_count": 0,
        "average_time": 0.0,
        "slowest_time": 0.0,
        "total_time": 0.0,
    }


def test_performance_stats_average_over_recorded_updates(coordinator):
    """The average is the recorded total divided by the update count."""
    coordinator._update_count = 4
    coordinator._total_update_time = 10.0
    coordinator._slowest_update = 4.0

    stats = coordinator.get_performance_stats()

    assert stats["update_count"] == 4
    assert stats["average_time"] == 2.5
    assert stats["slowest_time"] == 4.0
    assert stats["total_time"] == 10.0


def test_mqtt_telemetry_without_a_manager(coordinator):
    """Telemetry is still readable before MQTT exists, reporting disconnected."""
    coordinator.mqtt_manager = None

    telemetry = coordinator.get_mqtt_telemetry()

    assert telemetry["mqtt_connected"] is False
    assert telemetry["mqtt_connected_since"] is None


def test_mqtt_telemetry_reflects_the_live_connection(coordinator):
    """Connection state and counters come straight from the manager."""
    mgr = MagicMock()
    mgr.is_connected = True
    mgr.connected_since = 1234.0
    coordinator.mqtt_manager = mgr
    coordinator._total_requests_sent = 7
    coordinator._total_responses_received = 6
    coordinator._consecutive_timeouts = 1

    telemetry = coordinator.get_mqtt_telemetry()

    assert telemetry["mqtt_connected"] is True
    assert telemetry["mqtt_connected_since"] == 1234.0
    assert telemetry["total_requests_sent"] == 7
    assert telemetry["total_responses_received"] == 6
    assert telemetry["consecutive_timeouts"] == 1


def test_device_cache_is_rebuilt_from_the_device_list(coordinator):
    """Refreshing the cache drops devices that are no longer present."""
    first, second = _device(MAC), _device("11:22:33:44:55:66")
    coordinator.devices = [first, second]
    coordinator._update_device_cache()
    assert set(coordinator._devices_by_mac) == {MAC, "11:22:33:44:55:66"}

    coordinator.devices = [second]
    coordinator._update_device_cache()
    assert set(coordinator._devices_by_mac) == {"11:22:33:44:55:66"}


def test_field_unit_is_stripped_when_present(coordinator):
    """Units arrive padded from the library and are normalised."""
    status = MagicMock()
    status.get_field_unit.return_value = "  °F  "

    assert coordinator.get_field_unit_safe(status, "dhw_temperature") == "°F"


@pytest.mark.parametrize(
    "returned", [None, "", 42], ids=["none", "empty", "not-a-string"]
)
def test_field_unit_rejects_unusable_values(coordinator, returned):
    """Anything that is not a non-empty string is reported as no unit."""
    status = MagicMock()
    status.get_field_unit.return_value = returned

    assert coordinator.get_field_unit_safe(status, "dhw_temperature") is None


def test_field_unit_without_a_status(coordinator):
    """No status means no unit, without touching the library."""
    assert coordinator.get_field_unit_safe(None, "dhw_temperature") is None


@pytest.mark.parametrize(
    "err", [AttributeError, TypeError, KeyError, ValueError, ImportError]
)
def test_field_unit_swallows_library_errors(coordinator, err):
    """Entities read units on every state write; a raise there is not useful."""
    status = MagicMock()
    status.get_field_unit.side_effect = err("nope")

    assert coordinator.get_field_unit_safe(status, "dhw_temperature") is None


# ---------------------------------------------------------------------------
# _async_refresh_schedules
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_schedule_refresh_requests_both_schedules(coordinator):
    """A refresh re-reads reservations and TOU settings for the device.

    The reservation read waits for the device's reply rather than
    publishing and hoping, so a dropped reply is noticed rather than
    leaving stale state until the next cycle.
    """
    schedule = {"reservation_use": 2, "reservation": []}

    async def answer(mac):
        coordinator._handle_reservation_update_in_loop(mac, schedule)
        return True

    coordinator.async_request_reservations = AsyncMock(side_effect=answer)
    coordinator.async_request_tou_settings = AsyncMock(return_value=True)

    await coordinator._async_refresh_schedules(MAC)

    coordinator.async_request_reservations.assert_awaited_once_with(MAC)
    coordinator.async_request_tou_settings.assert_awaited_once_with(MAC)
    assert coordinator.reservation_schedules[MAC] == schedule


@pytest.mark.asyncio
async def test_schedule_refresh_still_reads_tou_when_reservations_are_lost(
    coordinator,
):
    """A missing reservation reply must not skip the TOU read."""
    coordinator.async_request_reservations = AsyncMock(return_value=True)
    coordinator.async_request_tou_settings = AsyncMock(return_value=True)

    with patch(
        "custom_components.nwp500.coordinator._INITIAL_RESERVATION_TIMEOUT",
        0.01,
    ):
        await coordinator._async_refresh_schedules(MAC)

    coordinator.async_request_tou_settings.assert_awaited_once_with(MAC)


@pytest.mark.asyncio
async def test_schedule_refresh_warns_only_when_every_attempt_is_lost(
    coordinator, caplog
):
    """A recovered miss stays at DEBUG; losing every attempt warns once."""
    coordinator.async_update_listeners = MagicMock()
    replies = iter([False, True])

    async def answer_second(mac):
        if next(replies):
            coordinator._handle_reservation_update_in_loop(
                mac, {"reservation": []}
            )
        return True

    coordinator.async_request_reservations = AsyncMock(
        side_effect=answer_second
    )
    coordinator.async_request_tou_settings = AsyncMock(return_value=True)

    with (
        patch(
            "custom_components.nwp500.coordinator._INITIAL_RESERVATION_TIMEOUT",
            0.01,
        ),
        caplog.at_level(logging.DEBUG, logger="custom_components.nwp500"),
    ):
        await coordinator._async_refresh_schedules(MAC)
        assert not [r for r in caplog.records if r.levelno >= logging.WARNING]

        coordinator.async_request_reservations = AsyncMock(return_value=True)
        await coordinator._async_refresh_schedules(MAC)

    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1
    assert "did not report its reservation schedule" in warnings[0].getMessage()


@pytest.mark.asyncio
async def test_schedule_refresh_does_not_blame_the_device_for_a_lost_publish(
    coordinator, caplog
):
    """A request that never went out is not the device failing to answer.

    A refresh racing with MQTT teardown cannot publish. Warning that the
    device did not report its schedule would misattribute that, and would
    add warnings during exactly the disconnect this logging keeps quiet.
    """
    coordinator.async_request_reservations = AsyncMock(return_value=False)
    coordinator.async_request_tou_settings = AsyncMock(return_value=True)

    with caplog.at_level(logging.DEBUG, logger="custom_components.nwp500"):
        await coordinator._async_refresh_schedules(MAC)

    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []
    # One attempt, not the full retry run: nothing is owed an answer.
    assert coordinator.async_request_reservations.await_count == 1


@pytest.mark.asyncio
async def test_schedule_refresh_absorbs_a_timeout(coordinator):
    """A slow schedule read must not surface as a failed status request.

    The caller counts TimeoutError toward a forced MQTT reconnect, so letting
    one escape here would make a slow schedule look like a dead connection.
    """
    coordinator.async_request_reservations = AsyncMock(side_effect=TimeoutError)
    coordinator.async_request_tou_settings = AsyncMock(return_value=True)

    await coordinator._async_refresh_schedules(MAC)

    # The TOU read still happens despite the reservation read timing out.
    coordinator.async_request_tou_settings.assert_awaited_once_with(MAC)


@pytest.mark.asyncio
async def test_schedule_refresh_absorbs_transport_errors(coordinator):
    """Transport failures are logged and ignored, never raised."""
    coordinator.async_request_reservations = AsyncMock(side_effect=OSError)
    coordinator.async_request_tou_settings = AsyncMock(side_effect=RuntimeError)

    await coordinator._async_refresh_schedules(MAC)


# ---------------------------------------------------------------------------
# _setup_clients
#
# The distinction that matters here is retriable vs non-retriable auth
# failure: a transient network blip must not push the user into a reauth
# flow, while a genuinely rejected credential must.
# ---------------------------------------------------------------------------


@pytest.fixture
def setup_clients_env(coordinator, mock_hass):
    """Patch the nwp500 SDK surface that _setup_clients reaches for."""
    auth = MagicMock()
    auth.__aenter__ = AsyncMock(return_value=auth)
    auth.close = AsyncMock()
    auth.current_tokens = None

    api = MagicMock()
    api.list_devices = AsyncMock(return_value=[_device(MAC)])

    mqtt = MagicMock()
    mqtt.setup = AsyncMock(return_value=True)
    mqtt.subscribe_device = AsyncMock()
    mqtt.start_periodic_requests = AsyncMock()
    mqtt.request_device_info = AsyncMock()
    mqtt.disconnect = AsyncMock()

    # The setup reservation and diagnostics reads wait for the device's
    # reply, so a mock that never answers would make every test using this
    # fixture sit through the retry timeouts. Answer both, as a working
    # device does.
    async def _send_command(device, command, **kwargs):
        mac = device.device_info.mac_address
        if command == "request_reservations":
            coordinator._handle_reservation_update_in_loop(
                mac,
                {"reservation_use": 2, "reservation": []},
            )
        elif command == "request_diagnostics":
            coordinator._handle_diagnostics_in_loop(mac, {"ts_data": {}})
        return True

    mqtt.send_command = AsyncMock(side_effect=_send_command)

    # The reads set-up does not wait for run as a real task.
    coordinator.entry.async_create_background_task = lambda _hass, coro, _name: (
        asyncio.ensure_future(coro)
    )

    with (
        patch("nwp500.NavienAuthClient", return_value=auth),
        patch("nwp500.NavienAPIClient", return_value=api),
        patch(
            "custom_components.nwp500.coordinator.NWP500MqttManager",
            return_value=mqtt,
        ),
        patch(
            "custom_components.nwp500.coordinator.ha_instance_id.async_get",
            AsyncMock(return_value="ha-id"),
        ),
    ):
        coordinator.hass = mock_hass
        yield coordinator, auth, api, mqtt


@pytest.mark.asyncio
async def test_setup_clients_connects_and_primes_each_device(
    setup_clients_env,
):
    """A successful setup subscribes, starts polling, and asks for device info."""
    coordinator, _auth, _api, mqtt = setup_clients_env

    await coordinator._setup_clients()
    await coordinator.async_wait_initial_reads()

    assert list(coordinator._devices_by_mac) == [MAC]
    mqtt.subscribe_device.assert_awaited_once()
    mqtt.start_periodic_requests.assert_awaited_once()
    mqtt.request_device_info.assert_awaited_once()
    # One publish each for the reservation and diagnostics reads: the
    # device answered both, so neither needed retrying. No recirculation
    # schedule read: this
    # device's features have not arrived, so it is not known to support
    # one, and the library would refuse the query.
    assert [call.args[1] for call in mqtt.send_command.await_args_list] == [
        "request_reservations",
        "request_diagnostics",
    ]
    assert coordinator.reservation_schedules[MAC] == {
        "reservation_use": 2,
        "reservation": [],
    }


@pytest.mark.asyncio
async def test_setup_clients_continues_in_api_only_mode(setup_clients_env):
    """A failed MQTT connect degrades to API-only instead of failing setup."""
    coordinator, _auth, _api, mqtt = setup_clients_env
    mqtt.setup = AsyncMock(return_value=False)

    await coordinator._setup_clients()

    mqtt.subscribe_device.assert_not_called()
    assert list(coordinator._devices_by_mac) == [MAC]


@pytest.mark.asyncio
async def test_setup_clients_tolerates_priming_failures(setup_clients_env):
    """Initial device-info and reservation reads are best-effort."""
    coordinator, _auth, _api, mqtt = setup_clients_env
    mqtt.request_device_info = AsyncMock(side_effect=RuntimeError("boom"))
    mqtt.send_command = AsyncMock(side_effect=RuntimeError("boom"))

    await coordinator._setup_clients()

    assert list(coordinator._devices_by_mac) == [MAC]


@pytest.mark.asyncio
async def test_setup_clients_fails_when_the_account_has_no_devices(
    setup_clients_env,
):
    """An empty account is a setup failure with an actionable message."""
    coordinator, _auth, api, _mqtt = setup_clients_env
    api.list_devices = AsyncMock(return_value=[])

    with pytest.raises(UpdateFailed, match="No devices found"):
        await coordinator._setup_clients()


@pytest.mark.asyncio
async def test_invalid_credentials_start_a_reauth_flow(
    setup_clients_env, caplog
):
    """A rejected credential is not retriable, so ask the user to re-auth."""
    from nwp500.exceptions import InvalidCredentialsError

    coordinator, auth, _api, _mqtt = setup_clients_env
    auth.__aenter__ = AsyncMock(side_effect=InvalidCredentialsError("nope"))

    # Home Assistant starts the reauth flow and stops retrying the
    # rejected password.
    with pytest.raises(ConfigEntryAuthFailed, match="Authentication failed"):
        await coordinator._setup_clients()

    # Logs end up in issues; the account's email stays out of them.
    assert "Invalid credentials" in caplog.text
    assert "test@example.com" not in caplog.text


@pytest.mark.asyncio
async def test_retriable_auth_error_does_not_nag_the_user(setup_clients_env):
    """A transient network failure during auth must not trigger reauth.

    nwp500-python marks transient auth/refresh failures retriable; treating
    those as credential failures would push a reauth notification at every
    network blip.
    """
    from nwp500.exceptions import TokenRefreshError

    coordinator, auth, _api, _mqtt = setup_clients_env
    auth.__aenter__ = AsyncMock(
        side_effect=TokenRefreshError("network", retriable=True)
    )

    with pytest.raises(UpdateFailed, match="Authentication error"):
        await coordinator._setup_clients()

    coordinator.entry.async_start_reauth.assert_not_called()


@pytest.mark.asyncio
async def test_non_retriable_auth_error_starts_reauth(setup_clients_env):
    """A genuine token failure does ask the user to re-authenticate."""
    from nwp500.exceptions import AuthenticationError

    coordinator, auth, _api, _mqtt = setup_clients_env
    auth.__aenter__ = AsyncMock(
        side_effect=AuthenticationError("rejected", retriable=False)
    )

    with pytest.raises(ConfigEntryAuthFailed, match="Authentication failed"):
        await coordinator._setup_clients()


@pytest.mark.parametrize(
    "err", [RuntimeError("x"), OSError("x"), TimeoutError("x")]
)
@pytest.mark.asyncio
async def test_transport_failures_become_update_failed(setup_clients_env, err):
    """Connection-level failures are reported as retriable setup failures."""
    coordinator, _auth, api, _mqtt = setup_clients_env
    api.list_devices = AsyncMock(side_effect=err)

    with pytest.raises(UpdateFailed, match="Failed to connect"):
        await coordinator._setup_clients()

    coordinator.entry.async_start_reauth.assert_not_called()


# ---------------------------------------------------------------------------
# Stored token restore
#
# Reusing a valid token skips a full authentication on every HA restart, so
# the expiry and corruption branches decide real API load.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_save_tokens_keeps_the_signed_in_user_seq(coordinator, mock_hass):
    """A sign-in's user_seq is stored for the starts that restore tokens."""
    from custom_components.nwp500.const import CONF_USER_SEQ

    tokens = MagicMock()
    tokens.to_dict.return_value = {"access_token": "abc"}
    coordinator.auth_client = MagicMock()
    coordinator.auth_client.current_tokens = tokens
    coordinator.auth_client.current_user.user_seq = 36283

    await coordinator._save_tokens()

    data = mock_hass.config_entries.async_update_entry.call_args[1]["data"]
    assert data[CONF_USER_SEQ] == 36283


@pytest.mark.parametrize("user", [None, "no_seq"])
@pytest.mark.asyncio
async def test_save_tokens_after_a_restore_keeps_the_stored_user_seq(
    coordinator, mock_hass, mock_entry, user
):
    """Restored tokens bring no user info; the stored user_seq stays."""
    from custom_components.nwp500.const import CONF_USER_SEQ

    mock_entry.data = {**mock_entry.data, CONF_USER_SEQ: 36283}
    tokens = MagicMock()
    tokens.to_dict.return_value = {"access_token": "abc"}
    coordinator.auth_client = MagicMock()
    coordinator.auth_client.current_tokens = tokens
    if user is None:
        coordinator.auth_client.current_user = None
    else:
        coordinator.auth_client.current_user.user_seq = 0

    await coordinator._save_tokens()

    data = mock_hass.config_entries.async_update_entry.call_args[1]["data"]
    assert data[CONF_USER_SEQ] == 36283


@pytest.mark.asyncio
async def test_the_stored_user_seq_reaches_the_mqtt_manager(setup_clients_env):
    """The MQTT client ID is built from it when sign-in was skipped."""
    from custom_components.nwp500.const import CONF_USER_SEQ

    coordinator, _auth, _api, _mqtt = setup_clients_env
    coordinator.entry.data = {
        "email": "test@example.com",
        "password": "password",
        CONF_USER_SEQ: 36283,
    }

    with patch(
        "custom_components.nwp500.coordinator.NWP500MqttManager"
    ) as manager_cls:
        manager_cls.return_value = _mqtt
        await coordinator._setup_clients()

    assert manager_cls.call_args.kwargs["user_seq"] == 36283


@pytest.mark.asyncio
async def test_valid_stored_tokens_are_handed_to_the_auth_client(
    setup_clients_env,
):
    """A live token is passed through so startup can skip authentication."""
    from custom_components.nwp500.const import CONF_TOKEN_DATA

    coordinator, _auth, _api, _mqtt = setup_clients_env
    coordinator.entry.data = {
        "email": "test@example.com",
        "password": "password",
        CONF_TOKEN_DATA: {"access_token": "abc"},
    }
    restored = MagicMock()
    restored.is_expired = False

    with (
        patch("nwp500.auth.AuthTokens.model_validate", return_value=restored),
        patch("nwp500.NavienAuthClient") as auth_cls,
    ):
        auth_cls.return_value.__aenter__ = AsyncMock()
        auth_cls.return_value.current_tokens = None
        await coordinator._setup_clients()

    assert auth_cls.call_args.kwargs["stored_tokens"] is restored


@pytest.mark.asyncio
async def test_expired_stored_tokens_are_discarded(setup_clients_env):
    """An expired token is dropped so a full authentication happens."""
    from custom_components.nwp500.const import CONF_TOKEN_DATA

    coordinator, _auth, _api, _mqtt = setup_clients_env
    coordinator.entry.data = {
        "email": "test@example.com",
        "password": "password",
        CONF_TOKEN_DATA: {"access_token": "abc"},
    }
    restored = MagicMock()
    restored.is_expired = True

    with (
        patch("nwp500.auth.AuthTokens.model_validate", return_value=restored),
        patch("nwp500.NavienAuthClient") as auth_cls,
    ):
        auth_cls.return_value.__aenter__ = AsyncMock()
        auth_cls.return_value.current_tokens = None
        await coordinator._setup_clients()

    assert auth_cls.call_args.kwargs["stored_tokens"] is None


@pytest.mark.parametrize(
    "err", [KeyError("k"), ValueError("v"), TypeError("t")]
)
@pytest.mark.asyncio
async def test_corrupt_stored_tokens_fall_back_to_full_auth(
    setup_clients_env, err
):
    """Unreadable stored tokens must not wedge setup permanently."""
    from custom_components.nwp500.const import CONF_TOKEN_DATA

    coordinator, _auth, _api, _mqtt = setup_clients_env
    coordinator.entry.data = {
        "email": "test@example.com",
        "password": "password",
        CONF_TOKEN_DATA: {"garbage": True},
    }

    with (
        patch("nwp500.auth.AuthTokens.model_validate", side_effect=err),
        patch("nwp500.NavienAuthClient") as auth_cls,
    ):
        auth_cls.return_value.__aenter__ = AsyncMock()
        auth_cls.return_value.current_tokens = None
        await coordinator._setup_clients()

    assert auth_cls.call_args.kwargs["stored_tokens"] is None


@pytest.mark.asyncio
async def test_missing_library_is_reported_as_update_failed(coordinator):
    """A missing SDK surfaces as a setup failure, not an import traceback."""
    import builtins

    real_import = builtins.__import__

    def blocked(name, *args, **kwargs):
        if name == "nwp500":
            raise ImportError("no module named nwp500")
        return real_import(name, *args, **kwargs)

    with patch.object(builtins, "__import__", side_effect=blocked):
        with pytest.raises(UpdateFailed, match="not available"):
            await coordinator._setup_clients()


# ---------------------------------------------------------------------------
# MQTT reconnect callbacks handed to the library
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_reconnect_callback_schedules_a_refresh(setup_clients_env):
    """CONNECTION_RESUMED triggers an immediate coordinator refresh."""
    coordinator, _auth, _api, _mqtt = setup_clients_env

    with patch(
        "custom_components.nwp500.coordinator.NWP500MqttManager"
    ) as mqtt_cls:
        mqtt_cls.return_value.setup = AsyncMock(return_value=False)
        await coordinator._setup_clients()
        on_reconnected = mqtt_cls.call_args.kwargs["on_reconnected"]

    # The mock never awaits the coroutine, so close it to avoid a
    # "never awaited" RuntimeWarning masking real ones.
    coordinator.hass.async_create_task = MagicMock(
        side_effect=lambda coro: coro.close()
    )
    on_reconnected()

    coordinator.hass.async_create_task.assert_called_once()


@pytest.mark.asyncio
async def test_reconnection_failed_callback_fires_once_per_outage(
    setup_clients_env,
):
    """Repeat failure callbacks must not queue a refresh storm."""
    coordinator, _auth, _api, _mqtt = setup_clients_env

    with patch(
        "custom_components.nwp500.coordinator.NWP500MqttManager"
    ) as mqtt_cls:
        mqtt_cls.return_value.setup = AsyncMock(return_value=False)
        await coordinator._setup_clients()
        on_failed = mqtt_cls.call_args.kwargs["on_reconnection_failed"]

    coordinator.hass.async_create_task = MagicMock(
        side_effect=lambda coro: coro.close()
    )
    on_failed(3)
    on_failed(4)

    assert coordinator._mqtt_reconnection_failed_attempts == 3
    coordinator.hass.async_create_task.assert_called_once()


# ---------------------------------------------------------------------------
# Status push handling
# ---------------------------------------------------------------------------


def test_status_for_a_known_but_unseen_device_creates_its_entry(coordinator):
    """The first status for a known device populates its data slot."""
    coordinator.async_update_listeners = MagicMock()
    device = _device(MAC)
    coordinator.devices = [device]
    coordinator._update_device_cache()
    coordinator.data = {}
    status = MagicMock()

    coordinator._handle_status_update_in_loop(MAC, status)

    assert coordinator.data[MAC]["device"] is device
    assert coordinator.data[MAC]["status"] is status
    coordinator.async_update_listeners.assert_called_once()


def test_status_for_an_unknown_device_is_ignored(coordinator):
    """Traffic for a device this entry does not own is dropped silently."""
    coordinator.async_update_listeners = MagicMock()
    coordinator.data = {}

    coordinator._handle_status_update_in_loop("99:99:99:99:99:99", MagicMock())

    assert coordinator.data == {}
    coordinator.async_update_listeners.assert_not_called()


# ---------------------------------------------------------------------------
# _async_update_data boundaries
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_update_data_applies_a_changed_unit_system(
    coordinator, mock_hass
):
    """A unit system that no longer matches HA is transitioned before polling."""
    from homeassistant.const import UnitOfTemperature

    mock_hass.config.units.temperature_unit = UnitOfTemperature.CELSIUS
    coordinator.unit_system = "us_customary"
    coordinator.auth_client = AsyncMock()
    coordinator._atomic_unit_system_change = AsyncMock()

    with patch("nwp500.unit_system.set_unit_system"):
        await coordinator._async_update_data()

    coordinator._atomic_unit_system_change.assert_awaited_once_with("metric")


@pytest.mark.asyncio
async def test_update_data_wraps_unexpected_polling_failures(
    coordinator, mock_hass
):
    """An unexpected error while polling becomes UpdateFailed for HA."""
    device = _device(MAC)
    coordinator.devices = [device]
    coordinator.data = {}
    coordinator.auth_client = AsyncMock()
    coordinator.unit_system = "us_customary"
    mock_hass.config.units.temperature_unit = "\u00b0F"

    mqtt = MagicMock()
    mqtt.is_connected = True
    mqtt.request_status = AsyncMock(side_effect=ValueError("something odd"))
    coordinator.mqtt_manager = mqtt

    with patch("nwp500.unit_system.set_unit_system"):
        with pytest.raises(UpdateFailed, match="Error communicating with API"):
            await coordinator._async_update_data()


def test_status_push_swallows_handler_errors(coordinator):
    """Status handling is isolated from callback-thread failures too."""
    device = _device(MAC)
    coordinator.devices = [device]
    coordinator._update_device_cache()
    coordinator.data = {MAC: {"device": device, "status": None}}
    coordinator.async_update_listeners = MagicMock(
        side_effect=RuntimeError("listener exploded")
    )

    coordinator._handle_status_update_in_loop(MAC, MagicMock())

    assert coordinator.data[MAC]["status"] is not None


# ---------------------------------------------------------------------------
# _async_update_data failure envelope
#
# Everything the update does, including client bootstrap, has to end up as
# UpdateFailed for the HA layer -- while deliberate UpdateFailed messages
# survive intact rather than being re-wrapped.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_setup_failure_during_update_becomes_update_failed(
    coordinator, mock_hass
):
    """An unexpected error from client bootstrap is wrapped, not leaked.

    _setup_clients() runs inside the update, so anything escaping it must
    reach Home Assistant as UpdateFailed like any other update failure.
    """
    from homeassistant.const import UnitOfTemperature

    mock_hass.config.units.temperature_unit = UnitOfTemperature.CELSIUS
    coordinator.unit_system = "metric"
    coordinator.auth_client = None
    coordinator._setup_clients = AsyncMock(
        side_effect=ValueError("something odd")
    )

    with patch("nwp500.unit_system.set_unit_system"):
        with pytest.raises(UpdateFailed, match="Error communicating with API"):
            await coordinator._async_update_data()


@pytest.mark.asyncio
async def test_setup_clients_own_update_failed_is_not_rewrapped(
    coordinator, mock_hass
):
    """_setup_clients already reports actionable failures; keep its wording."""
    from homeassistant.const import UnitOfTemperature

    mock_hass.config.units.temperature_unit = UnitOfTemperature.CELSIUS
    coordinator.unit_system = "metric"
    coordinator.auth_client = None
    coordinator._setup_clients = AsyncMock(
        side_effect=UpdateFailed("No devices found for this account.")
    )

    with patch("nwp500.unit_system.set_unit_system"):
        with pytest.raises(UpdateFailed) as excinfo:
            await coordinator._async_update_data()

    assert str(excinfo.value) == "No devices found for this account."


@pytest.mark.asyncio
async def test_permanent_reconnect_failure_keeps_its_reauth_message(
    coordinator, mock_hass
):
    """The reauth instruction must not be buried under a transport error."""
    from homeassistant.const import UnitOfTemperature

    mock_hass.config.units.temperature_unit = UnitOfTemperature.CELSIUS
    coordinator.unit_system = "metric"
    coordinator.auth_client = AsyncMock()
    coordinator._mqtt_reconnection_failed_attempts = 5

    with patch("nwp500.unit_system.set_unit_system"):
        with pytest.raises(UpdateFailed, match="Please re-authenticate"):
            await coordinator._async_update_data()

    coordinator.entry.async_start_reauth.assert_called_once_with(
        coordinator.hass
    )


# ---------------------------------------------------------------------------
# _async_refresh_device_metadata
#
# `/device/list` carries the cloud-recorded fault and descaling window, which
# the device never sends over MQTT. It is otherwise read once, at setup.
# ---------------------------------------------------------------------------


def _metadata_coordinator(coordinator, devices=None):
    coordinator.api_client = MagicMock()
    coordinator.api_client.list_devices = AsyncMock(
        return_value=devices if devices is not None else [_device(MAC)]
    )
    coordinator.devices = [_device(MAC)]
    coordinator._update_device_cache()
    return coordinator


@pytest.mark.asyncio
async def test_device_metadata_is_refreshed_on_its_own_cycle(coordinator):
    """The re-read is periodic, not every update cycle."""
    from custom_components.nwp500.const import DEVICE_METADATA_REFRESH_CYCLES

    refreshed = _device(MAC)
    coord = _metadata_coordinator(coordinator, [refreshed])

    for _ in range(DEVICE_METADATA_REFRESH_CYCLES - 1):
        await coord._async_refresh_device_metadata()
    coord.api_client.list_devices.assert_not_called()

    await coord._async_refresh_device_metadata()

    coord.api_client.list_devices.assert_awaited_once()
    assert coord.devices == [refreshed]
    assert coord._devices_by_mac[MAC] is refreshed


@pytest.mark.asyncio
async def test_failed_metadata_refresh_keeps_the_known_devices(coordinator):
    """A refresh failure must not empty the device list entities are keyed on."""
    coord = _metadata_coordinator(coordinator)
    known = coord.devices
    coord.api_client.list_devices = AsyncMock(side_effect=TimeoutError)
    coord._device_metadata_counter = -1

    await coord._async_refresh_device_metadata()

    assert coord.devices is known


@pytest.mark.asyncio
async def test_metadata_refresh_keeps_a_device_the_cloud_omitted(coordinator):
    """A device missing from one listing must not disappear.

    Entities and MQTT subscriptions are keyed to the devices known at
    setup, so dropping one here would break every service call for it
    until the integration was reloaded.
    """
    other = _device("11:22:33:44:55:66")
    coord = _metadata_coordinator(coordinator)
    coord.devices = [coord.devices[0], other]
    coord._update_device_cache()
    # The listing comes back with only the first device.
    coord.api_client.list_devices = AsyncMock(return_value=[_device(MAC)])
    coord._device_metadata_counter = -1

    await coord._async_refresh_device_metadata()

    assert coord._devices_by_mac["11:22:33:44:55:66"] is other


@pytest.mark.asyncio
async def test_metadata_refresh_does_not_adopt_an_unknown_device(coordinator):
    """A device new to the account has no entities and no subscription.

    Adding it here would put it in the coordinator's data with neither,
    so membership changes are left to a reload.
    """
    coord = _metadata_coordinator(
        coordinator, [_device(MAC), _device("99:99:99:99:99:99")]
    )
    coord._device_metadata_counter = -1

    await coord._async_refresh_device_metadata()

    assert list(coord._devices_by_mac) == [MAC]


@pytest.mark.asyncio
async def test_metadata_refresh_absorbs_a_malformed_response(coordinator):
    """The library validates rows outside its own error wrapper.

    A surprise in the payload arrives as a ValidationError or a
    JSONDecodeError -- both ValueError. Letting one escape would fail the
    whole update cycle over metadata nothing else depends on.
    """
    coord = _metadata_coordinator(coordinator)
    known = coord.devices
    coord.api_client.list_devices = AsyncMock(
        side_effect=ValueError("1 validation error for Device")
    )
    coord._device_metadata_counter = -1

    await coord._async_refresh_device_metadata()

    assert coord.devices is known


@pytest.mark.asyncio
async def test_empty_metadata_refresh_keeps_the_known_devices(coordinator):
    """An empty listing is treated as a bad answer, not as "no devices"."""
    coord = _metadata_coordinator(coordinator, [])
    known = coord.devices
    coord._device_metadata_counter = -1

    await coord._async_refresh_device_metadata()

    assert coord.devices is known


@pytest.mark.asyncio
async def test_metadata_refresh_without_an_api_client_is_a_no_op(coordinator):
    """Called before setup completes, it neither raises nor advances."""
    coordinator.api_client = None

    await coordinator._async_refresh_device_metadata()

    assert coordinator._device_metadata_counter == 0


def test_cloud_error_and_descaling_are_read_from_the_device(coordinator):
    """The accessors read the REST blocks the sensors expose."""
    device = _device(MAC)
    coordinator.devices = [device]
    coordinator._update_device_cache()

    assert coordinator.get_device_error(MAC) is device.error
    assert coordinator.get_device_descaling(MAC) is device.descaling


def test_cloud_metadata_of_an_unknown_device_is_none(coordinator):
    """An unrecognised MAC reports nothing rather than raising."""
    assert coordinator.get_device_error("99:99:99:99:99:99") is None
    assert coordinator.get_device_descaling("99:99:99:99:99:99") is None


# ---------------------------------------------------------------------------
# async_fetch_energy_usage
#
# A report pulled on demand: the device answers only when asked, nothing is
# cached, and no entity reads the result.
# ---------------------------------------------------------------------------


def _energy_response(year: int, months: list[int]) -> dict:
    """A reply covering the given period."""
    return {
        "total": {"heat_pump_usage": 5},
        "usage": [
            {"year": year, "month": month, "data": []} for month in months
        ],
    }


@pytest.mark.asyncio
async def test_fetch_energy_usage_returns_the_devices_reply(coordinator):
    """The response delivered over MQTT is handed back to the caller."""
    response = _energy_response(2026, [8])

    async def reply(mac, command, **kwargs):
        assert command == "request_energy_usage"
        assert kwargs == {"year": 2026, "months": [8]}
        coordinator._handle_energy_usage_in_loop(mac, response)
        return True

    coordinator.async_send_command = AsyncMock(side_effect=reply)

    assert (
        await coordinator.async_fetch_energy_usage(MAC, 2026, [8]) == response
    )
    assert coordinator._energy_request is None


@pytest.mark.asyncio
async def test_a_late_reply_is_not_handed_to_the_next_request(coordinator):
    """A straggler from a timed-out request must not answer the next one.

    The reply topic is shared, so the payload carries nothing tying it to
    the request that produced it; the pending slot is cleared on timeout
    precisely so a late arrival has nobody to be given to.
    """
    coordinator.async_send_command = AsyncMock(return_value=True)

    # First request gives up.
    assert (
        await coordinator.async_fetch_energy_usage(MAC, 2026, [7], timeout=0.01)
        is None
    )

    # Its reply arrives while a second request is outstanding.
    late = _energy_response(2026, [7])

    async def reply_late(mac, command, **kwargs):
        coordinator._handle_energy_usage_in_loop(mac, late)
        return True

    coordinator.async_send_command = AsyncMock(side_effect=reply_late)

    assert (
        await coordinator.async_fetch_energy_usage(MAC, 2026, [8], timeout=0.01)
        is None
    )


@pytest.mark.asyncio
async def test_an_empty_late_reply_is_not_handed_to_the_next_request(
    coordinator,
):
    """A reply carrying no months matches every request.

    So once a request has gone unanswered it cannot be told apart from a
    straggler -- and accepting it would hand back an all-zero report as
    though the device had measured it.
    """
    coordinator.async_send_command = AsyncMock(return_value=True)

    assert (
        await coordinator.async_fetch_energy_usage(MAC, 2026, [7], timeout=0.01)
        is None
    )

    empty = {"total": {"heat_pump_usage": 0}, "usage": []}

    async def reply_empty(mac, command, **kwargs):
        coordinator._handle_energy_usage_in_loop(mac, empty)
        return True

    coordinator.async_send_command = AsyncMock(side_effect=reply_empty)

    assert (
        await coordinator.async_fetch_energy_usage(MAC, 2026, [8], timeout=0.01)
        is None
    )


@pytest.mark.asyncio
async def test_an_empty_reply_answers_when_no_request_has_timed_out(
    coordinator,
):
    """Nothing can be in flight yet, so an empty reply means no data.

    A device asked about a month it has nothing recorded for answers
    exactly this way, and reporting that as a failure would be wrong.
    """
    empty = {"total": {}, "usage": []}

    async def reply_empty(mac, command, **kwargs):
        coordinator._handle_energy_usage_in_loop(mac, empty)
        return True

    coordinator.async_send_command = AsyncMock(side_effect=reply_empty)

    assert await coordinator.async_fetch_energy_usage(MAC, 2026, [8]) == empty


@pytest.mark.asyncio
async def test_a_reply_for_another_period_is_ignored(coordinator):
    """August's usage is not an answer to a question about September."""

    async def wrong_period(mac, command, **kwargs):
        coordinator._handle_energy_usage_in_loop(
            mac, _energy_response(2026, [8])
        )
        return True

    coordinator.async_send_command = AsyncMock(side_effect=wrong_period)

    assert (
        await coordinator.async_fetch_energy_usage(MAC, 2026, [9], timeout=0.01)
        is None
    )


@pytest.mark.asyncio
async def test_a_reply_dispatched_under_another_mac_still_answers(coordinator):
    """One reply is delivered to every subscribed device's callback.

    The MAC a callback was registered under says nothing about which
    device replied, so matching on it would drop the answer whenever the
    other device's callback fired first.
    """
    response = _energy_response(2026, [8])

    async def reply_as_other_device(mac, command, **kwargs):
        coordinator._handle_energy_usage_in_loop("11:22:33:44:55:66", response)
        return True

    coordinator.async_send_command = AsyncMock(
        side_effect=reply_as_other_device
    )

    assert (
        await coordinator.async_fetch_energy_usage(MAC, 2026, [8]) == response
    )


@pytest.mark.asyncio
async def test_a_month_with_no_data_is_still_an_answer(coordinator):
    """The device omits months it has nothing for; that is not a mismatch."""
    response = _energy_response(2026, [7])

    async def reply(mac, command, **kwargs):
        coordinator._handle_energy_usage_in_loop(mac, response)
        return True

    coordinator.async_send_command = AsyncMock(side_effect=reply)

    assert (
        await coordinator.async_fetch_energy_usage(MAC, 2026, [7, 8])
        == response
    )


@pytest.mark.asyncio
async def test_fetch_energy_usage_returns_none_when_request_fails(coordinator):
    """A publish failure short-circuits instead of waiting out the timeout."""
    coordinator.async_send_command = AsyncMock(return_value=False)

    async with asyncio.timeout(1):
        assert (
            await coordinator.async_fetch_energy_usage(MAC, 2026, [8]) is None
        )
    assert coordinator._energy_request is None


@pytest.mark.asyncio
async def test_fetch_energy_usage_times_out_and_cleans_up(coordinator):
    """A silent device yields None, and leaves no waiter behind."""
    coordinator.async_send_command = AsyncMock(return_value=True)

    assert (
        await coordinator.async_fetch_energy_usage(MAC, 2026, [8], timeout=0.01)
        is None
    )
    assert coordinator._energy_request is None


@pytest.mark.asyncio
async def test_energy_reports_are_answered_one_at_a_time(coordinator):
    """The reply topic is keyed by client, not by device.

    Two questions in flight at once could therefore be crossed, so the
    second must wait for the first to be answered.
    """
    in_flight = 0
    peak = 0

    async def slow_request(mac, command, **kwargs):
        nonlocal in_flight, peak
        in_flight += 1
        peak = max(peak, in_flight)
        await asyncio.sleep(0)
        in_flight -= 1
        return True

    coordinator.async_send_command = AsyncMock(side_effect=slow_request)

    await asyncio.gather(
        coordinator.async_fetch_energy_usage(MAC, 2026, [8], timeout=0.01),
        coordinator.async_fetch_energy_usage(MAC, 2026, [9], timeout=0.01),
    )

    assert peak == 1


def test_energy_usage_is_not_cached(coordinator, mock_hass):
    """Nothing subscribes to this, so nothing stores it either."""
    coordinator.async_update_listeners = MagicMock()

    coordinator._handle_energy_usage_in_loop(MAC, {"total": {}, "usage": []})

    assert not hasattr(coordinator, "energy_usage")
    mock_hass.bus.async_fire.assert_not_called()
    coordinator.async_update_listeners.assert_not_called()


def test_energy_usage_skips_an_already_resolved_waiter(coordinator):
    """A waiter abandoned by a timeout must not be resolved twice."""
    loop = asyncio.new_event_loop()
    try:
        done: asyncio.Future = loop.create_future()
        done.set_result({"stale": True})
        coordinator._energy_request = {
            "mac_address": MAC,
            "year": 2026,
            "months": [8],
            "future": done,
        }

        coordinator._handle_energy_usage_in_loop(MAC, {"total": {}})

        assert done.result() == {"stale": True}
    finally:
        loop.close()


def test_an_unsolicited_energy_reply_is_discarded(coordinator):
    """Nothing outstanding means nothing to hand it to."""
    coordinator._energy_request = None

    coordinator._handle_energy_usage_in_loop(MAC, {"total": {}, "usage": []})

    assert coordinator._energy_request is None


@pytest.mark.asyncio
async def test_an_empty_straggler_is_not_handed_to_a_later_request(
    coordinator,
):
    """A matched reply is not proof the straggler has landed.

    Regression test. Clearing the ambiguity on the next period-bearing
    reply looked reasonable, but that reply is not necessarily the
    outstanding one: July times out, August answers properly, and then
    July's empty reply arrives while September is waiting. Carrying no
    months, it matches September's request, and with the flag already
    cleared it was handed over as September's answer -- an all-zero report
    presented as measured data.
    """
    coordinator.async_send_command = AsyncMock(return_value=True)
    assert (
        await coordinator.async_fetch_energy_usage(MAC, 2026, [7], timeout=0.01)
        is None
    )

    august = _energy_response(2026, [8])

    async def reply_august(mac, command, **kwargs):
        coordinator._handle_energy_usage_in_loop(mac, august)
        return True

    coordinator.async_send_command = AsyncMock(side_effect=reply_august)
    assert await coordinator.async_fetch_energy_usage(MAC, 2026, [8]) == august

    # July's reply finally arrives, empty, while September waits.
    empty = {"total": {}, "usage": []}

    async def reply_empty(mac, command, **kwargs):
        coordinator._handle_energy_usage_in_loop(mac, empty)
        return True

    coordinator.async_send_command = AsyncMock(side_effect=reply_empty)
    assert (
        await coordinator.async_fetch_energy_usage(MAC, 2026, [9], timeout=0.05)
        is None
    )


@pytest.mark.asyncio
async def test_empty_replies_are_trusted_again_once_the_window_expires(
    coordinator,
):
    """The ambiguity is bounded, so it cannot latch on for good.

    A device asked about a month it has nothing recorded for answers with
    an empty payload, and that must stay reportable. Before, a single
    timeout disabled empty replies for the life of the coordinator.
    """
    coordinator.async_send_command = AsyncMock(return_value=True)
    assert (
        await coordinator.async_fetch_energy_usage(MAC, 2026, [7], timeout=0.01)
        is None
    )
    assert coordinator._energy_straggler_possible is True

    # Wind the deadline into the past, as the passage of time would.
    coordinator._energy_straggler_deadline = time.monotonic() - 1
    assert coordinator._energy_straggler_possible is False

    empty = {"total": {}, "usage": []}

    async def reply_empty(mac, command, **kwargs):
        coordinator._handle_energy_usage_in_loop(mac, empty)
        return True

    coordinator.async_send_command = AsyncMock(side_effect=reply_empty)
    assert await coordinator.async_fetch_energy_usage(MAC, 2026, [9]) == empty


@pytest.mark.asyncio
async def test_the_straggler_window_is_measured_from_the_timeout(coordinator):
    """Each give-up reopens the window rather than extending a boolean."""
    from custom_components.nwp500.coordinator import (
        _ENERGY_STRAGGLER_WINDOW,
    )

    coordinator.async_send_command = AsyncMock(return_value=True)
    before = time.monotonic()
    assert (
        await coordinator.async_fetch_energy_usage(MAC, 2026, [7], timeout=0.01)
        is None
    )

    deadline = coordinator._energy_straggler_deadline
    assert before + _ENERGY_STRAGGLER_WINDOW <= deadline
    assert deadline <= time.monotonic() + _ENERGY_STRAGGLER_WINDOW


# ---------------------------------------------------------------------------
# _async_request_initial_tou
#
# The TOU plan is read once at setup so its sensor is populated from the
# start, instead of staying unknown until the first periodic schedule
# refresh -- roughly twenty minutes after every restart.
# ---------------------------------------------------------------------------


def _device_with_mac(mac: str = MAC) -> MagicMock:
    device = MagicMock()
    device.device_info.mac_address = mac
    return device


@pytest.mark.asyncio
async def test_initial_tou_read_happens_when_device_info_has_arrived(
    coordinator,
):
    """With the controller serial known, the plan is read at setup."""
    features = MagicMock()
    features.controller_serial_number = "56496061BT22230408"
    coordinator.device_features = {MAC: features}
    coordinator.async_request_tou_settings = AsyncMock(return_value=True)

    await coordinator._async_request_initial_tou(_device_with_mac())

    coordinator.async_request_tou_settings.assert_awaited_once_with(MAC)


@pytest.mark.asyncio
async def test_initial_tou_read_is_skipped_before_device_info_arrives(
    coordinator,
):
    """A device that has not reported yet is skipped, not failed.

    The read is keyed by the controller serial number, which only the MQTT
    device-info response publishes. Calling anyway would log an error for a
    condition the periodic refresh recovers from on its own.
    """
    coordinator.device_features = {}
    coordinator.async_request_tou_settings = AsyncMock(return_value=True)

    await coordinator._async_request_initial_tou(_device_with_mac())

    coordinator.async_request_tou_settings.assert_not_awaited()


@pytest.mark.asyncio
async def test_initial_tou_read_is_skipped_when_the_serial_is_blank(
    coordinator,
):
    """Features present but no serial is the same not-ready condition."""
    features = MagicMock()
    features.controller_serial_number = ""
    coordinator.device_features = {MAC: features}
    coordinator.async_request_tou_settings = AsyncMock(return_value=True)

    await coordinator._async_request_initial_tou(_device_with_mac())

    coordinator.async_request_tou_settings.assert_not_awaited()


@pytest.mark.asyncio
async def test_initial_tou_read_never_fails_setup(coordinator):
    """A failed read is logged and swallowed; setup must still complete."""
    from nwp500.exceptions import APIError

    features = MagicMock()
    features.controller_serial_number = "56496061BT22230408"
    coordinator.device_features = {MAC: features}
    coordinator.async_request_tou_settings = AsyncMock(
        side_effect=APIError("cloud unavailable")
    )

    # Must not raise.
    await coordinator._async_request_initial_tou(_device_with_mac())

    coordinator.async_request_tou_settings.assert_awaited_once_with(MAC)


@pytest.mark.asyncio
async def test_initial_tou_read_is_skipped_once_the_plan_is_read(coordinator):
    """Setup and the device info's arrival both ask; one read is enough."""
    features = MagicMock()
    features.controller_serial_number = "56496061BT22230408"
    coordinator.device_features = {MAC: features}
    coordinator.tou_schedules = {MAC: {"reservation": []}}
    coordinator.async_request_tou_settings = AsyncMock(return_value=True)

    await coordinator._async_request_initial_tou(_device_with_mac())

    coordinator.async_request_tou_settings.assert_not_awaited()


@pytest.mark.asyncio
async def test_overlapping_initial_tou_reads_read_once(coordinator):
    """Setup's read and the device info's must not both ask the cloud."""
    features = MagicMock()
    features.controller_serial_number = "56496061BT22230408"
    coordinator.device_features = {MAC: features}
    release = asyncio.Event()

    async def read(mac: str) -> bool:
        await release.wait()
        coordinator.tou_schedules[mac] = {"reservation": []}
        return True

    coordinator.async_request_tou_settings = AsyncMock(side_effect=read)
    first = asyncio.create_task(
        coordinator._async_request_initial_tou(_device_with_mac())
    )
    second = asyncio.create_task(
        coordinator._async_request_initial_tou(_device_with_mac())
    )
    await asyncio.sleep(0)
    release.set()
    await asyncio.gather(first, second)

    coordinator.async_request_tou_settings.assert_awaited_once_with(MAC)


@pytest.mark.asyncio
async def test_shutdown_cancels_a_pending_initial_tou_read(coordinator):
    """A read still waiting on the cloud must not outlive the entry."""
    started = asyncio.Event()

    async def read(mac: str) -> bool:
        started.set()
        await asyncio.Event().wait()
        return True

    coordinator.entry.async_create_background_task = lambda _hass, coro, _name: (
        asyncio.get_running_loop().create_task(coro)
    )
    coordinator.async_request_tou_settings = AsyncMock(side_effect=read)
    device = _device_with_mac()
    coordinator.devices = [device]
    coordinator._update_device_cache()
    features = MagicMock()
    features.controller_serial_number = "56496061BT22230408"
    features.model_dump = MagicMock(return_value={})
    coordinator._handle_feature_update_in_loop(MAC, features)
    task = coordinator._initial_tou_tasks[MAC]
    await started.wait()

    await coordinator.async_shutdown()

    assert task.cancelled()
    assert coordinator._initial_tou_tasks == {}


# ---------------------------------------------------------------------------
# unit_transition_guard
#
# Temperature-bearing callers must serialize against a unit-system
# transition, not check a flag and then yield: the conversion to device
# units reads the library's global unit context, and for an MQTT command
# that read happens inside the library after the caller has awaited.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_unit_guard_allows_work_when_no_transition_is_underway(
    coordinator,
):
    """The ordinary case: the block runs."""
    ran = False
    async with coordinator.unit_transition_guard("set the temperature"):
        ran = True
    assert ran is True


@pytest.mark.asyncio
async def test_unit_guard_refuses_while_a_transition_is_in_progress(
    coordinator,
):
    """A caller arriving mid-transition is told to try again."""
    coordinator._unit_change_in_progress = True

    with pytest.raises(HomeAssistantError, match="unit system change"):
        async with coordinator.unit_transition_guard("set a reservation"):
            raise AssertionError("the block must not run")


@pytest.mark.asyncio
async def test_unit_guard_blocks_a_transition_until_the_work_completes(
    coordinator,
):
    """The point of the lock: a transition cannot interleave with the work.

    _atomic_unit_system_change only ever runs while holding
    _unit_system_lock, so holding it across validation and dispatch means
    the global unit context cannot flip after a value has been validated
    but before the library encodes it.
    """
    order: list[str] = []
    released = asyncio.Event()

    async def work() -> None:
        async with coordinator.unit_transition_guard("set the temperature"):
            order.append("work-start")
            released.set()
            # Yield repeatedly so the transition would run here if it could.
            for _ in range(5):
                await asyncio.sleep(0)
            order.append("work-end")

    async def transition() -> None:
        await released.wait()
        async with coordinator._unit_system_lock:
            order.append("transition")

    await asyncio.gather(work(), transition())

    assert order == ["work-start", "work-end", "transition"]


@pytest.mark.asyncio
async def test_initial_tou_read_survives_an_unlisted_exception(coordinator):
    """The best-effort guarantee must not depend on an exception list.

    The plan is decoded with `10.0 ** decimal_point`, so a nonsense
    decimalPoint raises OverflowError -- an ArithmeticError, not a
    ValueError -- and a malformed API object raises AttributeError. Either
    escaping would become UpdateFailed and fail setup over a schedule read
    the periodic refresh retries anyway.
    """
    features = MagicMock()
    features.controller_serial_number = "56496061BT22230408"
    coordinator.device_features = {MAC: features}

    for err in (
        OverflowError("Numerical result out of range"),
        AttributeError("'NoneType' object has no attribute 'model_dump'"),
        KeyError("season"),
    ):
        coordinator.async_request_tou_settings = AsyncMock(side_effect=err)
        # Must not raise.
        await coordinator._async_request_initial_tou(_device_with_mac())


@pytest.mark.asyncio
async def test_initial_tou_read_still_propagates_cancellation(coordinator):
    """Broad does not mean swallowing shutdown.

    CancelledError derives from BaseException, so `except Exception` leaves
    it alone and teardown stays prompt.
    """
    features = MagicMock()
    features.controller_serial_number = "56496061BT22230408"
    coordinator.device_features = {MAC: features}
    coordinator.async_request_tou_settings = AsyncMock(
        side_effect=asyncio.CancelledError()
    )

    with pytest.raises(asyncio.CancelledError):
        await coordinator._async_request_initial_tou(_device_with_mac())


# ---------------------------------------------------------------------------
# _async_request_initial_reservations
#
# The read is published over MQTT and answered asynchronously. A reply has
# been observed reaching its topic without ever being dispatched to the
# subscription, which left the schedule sensor unknown until the periodic
# refresh twenty minutes later.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_initial_reservation_read_stops_once_the_device_answers(
    coordinator,
):
    """A device that replies is asked exactly once."""
    schedule = {"reservation_use": 2, "reservation": []}

    async def answer(mac):
        coordinator._handle_reservation_update_in_loop(mac, schedule)
        return True

    coordinator.async_request_reservations = AsyncMock(side_effect=answer)

    await coordinator._async_request_initial_reservations(_device_with_mac())

    assert coordinator.async_request_reservations.await_count == 1
    assert coordinator.reservation_schedules[MAC] == schedule


@pytest.mark.asyncio
async def test_initial_reservation_read_retries_a_dropped_reply(coordinator):
    """The whole point: a lost reply is asked for again.

    Fire-and-forget could not tell a delivered reply from a dropped one, so
    a drop cost a full refresh cycle of stale state.
    """
    from custom_components.nwp500.coordinator import (
        _INITIAL_RESERVATION_ATTEMPTS,
    )

    schedule = {"reservation_use": 2, "reservation": []}
    calls = 0

    async def drop_then_answer(mac):
        nonlocal calls
        calls += 1
        if calls > 1:
            coordinator._handle_reservation_update_in_loop(mac, schedule)
        return True

    coordinator.async_request_reservations = AsyncMock(
        side_effect=drop_then_answer
    )

    with patch(
        "custom_components.nwp500.coordinator._INITIAL_RESERVATION_TIMEOUT",
        0.01,
    ):
        await coordinator._async_request_initial_reservations(
            _device_with_mac()
        )

    assert calls == 2
    assert calls <= _INITIAL_RESERVATION_ATTEMPTS
    assert coordinator.reservation_schedules[MAC] == schedule


@pytest.mark.asyncio
async def test_initial_reservation_read_gives_up_without_failing_setup(
    coordinator,
):
    """A device that never answers is left to the periodic refresh."""
    from custom_components.nwp500.coordinator import (
        _INITIAL_RESERVATION_ATTEMPTS,
    )

    coordinator.async_request_reservations = AsyncMock(return_value=True)

    with patch(
        "custom_components.nwp500.coordinator._INITIAL_RESERVATION_TIMEOUT",
        0.01,
    ):
        # Must not raise.
        await coordinator._async_request_initial_reservations(
            _device_with_mac()
        )

    assert (
        coordinator.async_request_reservations.await_count
        == _INITIAL_RESERVATION_ATTEMPTS
    )
    assert MAC not in coordinator.reservation_schedules


@pytest.mark.asyncio
async def test_initial_reservation_read_never_fails_setup(coordinator):
    """An unexpected error is swallowed, like the TOU read beside it."""
    coordinator.async_request_reservations = AsyncMock(
        side_effect=RuntimeError("boom")
    )

    # Must not raise.
    await coordinator._async_request_initial_reservations(_device_with_mac())


@pytest.mark.asyncio
async def test_initial_reservation_read_propagates_cancellation(coordinator):
    """Broad does not mean swallowing shutdown."""
    coordinator.async_request_reservations = AsyncMock(
        side_effect=asyncio.CancelledError()
    )

    with pytest.raises(asyncio.CancelledError):
        await coordinator._async_request_initial_reservations(
            _device_with_mac()
        )


@pytest.mark.asyncio
async def test_periodic_refresh_retries_a_dropped_reply(coordinator):
    """The periodic read retries on the same terms as the setup read.

    It performed a single fetch, so a dropped reply still meant a full
    refresh cycle of stale state -- the thing waiting was meant to avoid.
    """
    schedule = {"reservation_use": 2, "reservation": []}
    calls = 0

    async def drop_then_answer(mac):
        nonlocal calls
        calls += 1
        if calls > 1:
            coordinator._handle_reservation_update_in_loop(mac, schedule)
        return True

    coordinator.async_request_reservations = AsyncMock(
        side_effect=drop_then_answer
    )
    coordinator.async_request_tou_settings = AsyncMock(return_value=True)

    with patch(
        "custom_components.nwp500.coordinator._INITIAL_RESERVATION_TIMEOUT",
        0.01,
    ):
        await coordinator._async_refresh_schedules(MAC)

    assert calls == 2
    assert coordinator.reservation_schedules[MAC] == schedule
    # The TOU read still follows, whatever the reservation read did.
    coordinator.async_request_tou_settings.assert_awaited_once_with(MAC)


@pytest.mark.asyncio
async def test_periodic_refresh_stops_asking_once_answered(coordinator):
    """A device that replies is not asked a second time."""
    schedule = {"reservation_use": 2, "reservation": []}

    async def answer(mac):
        coordinator._handle_reservation_update_in_loop(mac, schedule)
        return True

    coordinator.async_request_reservations = AsyncMock(side_effect=answer)
    coordinator.async_request_tou_settings = AsyncMock(return_value=True)

    await coordinator._async_refresh_schedules(MAC)

    assert coordinator.async_request_reservations.await_count == 1


# ---------------------------------------------------------------------------
# _start_schedule_refresh
#
# The refresh waits on device replies, and every device reaches the refresh
# cycle on the same update, so it must not be awaited inside the status loop.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_schedule_refresh_does_not_block_the_status_loop(coordinator):
    """Dispatching returns immediately, whatever the device does."""
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_refresh(mac):
        started.set()
        await release.wait()

    coordinator._async_refresh_schedules = slow_refresh
    coordinator.hass = MagicMock()
    coordinator.hass.async_create_task = lambda coro, name=None: (
        asyncio.ensure_future(coro)
    )

    coordinator._start_schedule_refresh(MAC)
    await started.wait()  # the task really is running

    # The dispatching call already returned while the refresh is mid-flight.
    assert not coordinator._schedule_refresh_tasks[MAC].done()

    release.set()
    await coordinator._schedule_refresh_tasks[MAC]


@pytest.mark.asyncio
async def test_schedule_refresh_does_not_pile_up_per_device(coordinator):
    """A device still being refreshed is skipped, not queued."""
    release = asyncio.Event()
    calls = 0

    async def slow_refresh(mac):
        nonlocal calls
        calls += 1
        await release.wait()

    coordinator._async_refresh_schedules = slow_refresh
    coordinator.hass = MagicMock()
    coordinator.hass.async_create_task = lambda coro, name=None: (
        asyncio.ensure_future(coro)
    )

    coordinator._start_schedule_refresh(MAC)
    await asyncio.sleep(0)
    coordinator._start_schedule_refresh(MAC)
    coordinator._start_schedule_refresh(MAC)

    assert calls == 1

    release.set()
    await coordinator._schedule_refresh_tasks[MAC]

    # Once finished, a later cycle starts a fresh one.
    release.clear()
    coordinator._start_schedule_refresh(MAC)
    await asyncio.sleep(0)
    assert calls == 2
    release.set()
    await coordinator._schedule_refresh_tasks[MAC]


@pytest.mark.asyncio
async def test_every_device_is_primed_at_once(setup_clients_env):
    """Silent devices cost one wait for a reply, not one each."""
    coordinator, _auth, api, _mqtt = setup_clients_env

    macs = ["AA:BB:CC:DD:EE:01", "AA:BB:CC:DD:EE:02", "AA:BB:CC:DD:EE:03"]
    api.list_devices = AsyncMock(return_value=[_device(m) for m in macs])
    started: list[str] = []
    everyone = asyncio.Event()

    async def prime(device, *, reservations):
        assert reservations is True
        started.append(device.device_info.mac_address)
        if len(started) == len(macs):
            everyone.set()
        await everyone.wait()

    coordinator._async_prime_schedules = prime

    await coordinator._setup_clients()
    async with asyncio.timeout(5):
        await coordinator.async_wait_initial_reads()

    assert started == macs


@pytest.mark.asyncio
async def test_setup_does_not_wait_for_the_initial_reads(setup_clients_env):
    """A silent device does not hold up set-up, and unload ends its reads."""
    coordinator, _auth, _api, mqtt = setup_clients_env
    mqtt.send_command = AsyncMock(return_value=True)  # Never answered.

    async with asyncio.timeout(2):
        await coordinator._setup_clients()
    task = coordinator._initial_reads_task
    waiting = asyncio.ensure_future(coordinator.async_wait_initial_reads())
    while MAC not in coordinator._reservation_waiters:
        await asyncio.sleep(0)

    assert not task.done()
    assert not waiting.done()

    await coordinator.async_shutdown()

    assert task.cancelled()
    assert MAC not in coordinator._reservation_waiters
    # What waits for the reads goes on when they are cancelled.
    async with asyncio.timeout(2):
        await waiting
        await coordinator.async_wait_initial_reads()


@pytest.mark.asyncio
async def test_external_control_finds_the_reservations_read(setup_clients_env):
    """It may write to the heater at once, so set-up waits for the list.

    The list is read once, and the other reads are not waited for.
    """
    coordinator, _auth, _api, mqtt = setup_clients_env
    coordinator.entry.options = {CONF_CONTROL_ENABLED: True}
    answer = mqtt.send_command.side_effect
    release = asyncio.Event()

    async def slow_diagnostics(device, command, **kwargs):
        if command == "request_diagnostics":
            await release.wait()
        else:
            await asyncio.sleep(0.01)
        return await answer(device, command, **kwargs)

    mqtt.send_command = AsyncMock(side_effect=slow_diagnostics)

    async with asyncio.timeout(2):
        await coordinator._setup_clients()

    assert MAC in coordinator.reservation_schedules
    assert MAC not in coordinator.device_diagnostics

    release.set()
    await coordinator.async_wait_initial_reads()

    assert MAC in coordinator.device_diagnostics
    assert [call.args[1] for call in mqtt.send_command.await_args_list] == [
        "request_reservations",
        "request_diagnostics",
    ]


# ---------------------------------------------------------------------------
# nwp500-python 9.4.0: installer diagnostics, recirculation schedule, and the
# monthly energy query.
# ---------------------------------------------------------------------------


def test_diagnostics_reply_is_stored_and_pushed_to_entities(coordinator):
    """The counters are cached, unlike the energy report, because sensors read them."""
    coordinator.async_update_listeners = MagicMock()
    reading = {"ts_data": {"cumulated_pwr_hp": 1000}}

    coordinator._handle_diagnostics_in_loop(MAC, reading)

    assert coordinator.device_diagnostics[MAC] == reading
    coordinator.async_update_listeners.assert_called_once()


def test_recirculation_schedule_reply_is_stored_and_announced(coordinator):
    """Stored, fired on the bus, and pushed to entities, like reservations."""
    coordinator.async_update_listeners = MagicMock()
    schedule = {"reservation_use": 1, "reservation": []}

    coordinator._handle_recirculation_schedule_in_loop(MAC, schedule)

    assert coordinator.recirculation_schedules[MAC] == schedule
    coordinator.hass.bus.async_fire.assert_called_once_with(
        "nwp500_recirculation_schedule_updated",
        {"mac_address": MAC, "reservation_use": 1, "reservations": []},
    )
    coordinator.async_update_listeners.assert_called_once()


@pytest.mark.asyncio
async def test_request_diagnostics_publishes_the_query(wired):
    """The read is one publish; the reply arrives through the subscription."""
    assert await wired.async_request_diagnostics(MAC) is True

    wired.mqtt_manager.send_command.assert_awaited_once_with(
        wired._devices_by_mac[MAC], "request_diagnostics"
    )


@pytest.mark.asyncio
async def test_request_recirculation_schedule_publishes_the_query(wired):
    """Published only once the device is known to support scheduling."""
    features = MagicMock()
    features.recirc_reservation_use = True
    wired.device_features[MAC] = features

    assert await wired.async_request_recirculation_schedule(MAC) is True

    wired.mqtt_manager.send_command.assert_awaited_once_with(
        wired._devices_by_mac[MAC], "request_recirculation_schedule"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("known", [False, None])
async def test_recirculation_schedule_is_not_asked_of_a_device_without_it(
    wired, known
):
    """The library refuses the query on such a device, at ERROR, every time.

    Not asking is cheaper and quieter. A device whose features have not
    arrived yet (None) is treated the same way; the refresh asks again
    once they have.
    """
    if known is None:
        wired.device_features.clear()
    else:
        features = MagicMock()
        features.recirc_reservation_use = known
        wired.device_features[MAC] = features

    assert await wired.async_request_recirculation_schedule(MAC) is False

    wired.mqtt_manager.send_command.assert_not_called()


def test_supports_recirculation_schedule_follows_the_feature_flag(wired):
    assert wired.supports_recirculation_schedule(MAC) is False

    features = MagicMock()
    features.recirculation_use = True
    features.recirc_reservation_use = True
    wired.device_features[MAC] = features

    assert wired.supports_recirculation_schedule(MAC) is True


def test_supports_recirculation_is_unknown_until_the_features_arrive(wired):
    assert wired.supports_recirculation(MAC) is None

    features = MagicMock()
    features.recirculation_use = True
    wired.device_features[MAC] = features
    assert wired.supports_recirculation(MAC) is True

    features.recirculation_use = False
    assert wired.supports_recirculation(MAC) is False

    # A heater that leaves the flag out has no module.
    wired.device_features[MAC] = object()
    assert wired.supports_recirculation(MAC) is False


def test_no_recirculation_schedule_without_the_module(wired):
    """A heater can report the scheduling flag with no module to run."""
    features = MagicMock()
    features.recirculation_use = False
    features.recirc_reservation_use = True
    wired.device_features[MAC] = features

    assert wired.supports_recirculation_schedule(MAC) is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "request_name",
    ["async_request_diagnostics", "async_request_recirculation_schedule"],
)
async def test_on_demand_reads_of_an_unknown_device_are_refused(
    wired, request_name
):
    assert await getattr(wired, request_name)("99:99:99:99:99:99") is False

    wired.mqtt_manager.send_command.assert_not_called()


@pytest.mark.asyncio
async def test_schedule_refresh_also_asks_for_the_on_demand_reads(
    coordinator,
):
    """Lifetime counters and the pump schedule ride the schedule refresh."""
    schedule = {"reservation_use": 2, "reservation": []}

    async def answer(mac):
        coordinator._handle_reservation_update_in_loop(mac, schedule)
        return True

    async def answer_diagnostics(mac):
        coordinator._handle_diagnostics_in_loop(mac, {"ts_data": {}})
        return True

    coordinator.async_request_reservations = AsyncMock(side_effect=answer)
    coordinator.async_request_tou_settings = AsyncMock(return_value=True)

    async def answer_recirculation(mac):
        coordinator._handle_recirculation_schedule_in_loop(
            mac, {"reservation": []}
        )
        return True

    coordinator.async_request_diagnostics = AsyncMock(
        side_effect=answer_diagnostics
    )
    coordinator.async_request_recirculation_schedule = AsyncMock(
        side_effect=answer_recirculation
    )

    await coordinator._async_refresh_schedules(MAC)

    coordinator.async_request_diagnostics.assert_awaited_once_with(MAC)
    coordinator.async_request_recirculation_schedule.assert_awaited_once_with(
        MAC
    )


@pytest.mark.asyncio
async def test_diagnostics_read_retries_a_dropped_reply(coordinator, caplog):
    """The cloud does not always answer this query.

    Observed live: the request went out, no reply reached the response
    topic, and nothing asked again for twenty minutes -- leaving the two
    lifetime energy sensors unknown on the Energy dashboard meanwhile.
    The next cycle's identical request was answered in 4s.
    """
    coordinator.async_update_listeners = MagicMock()
    counters = {"ts_data": {"heat_pump_energy": 1278}}
    replies = iter([False, True])

    async def answer_second(mac):
        if next(replies):
            coordinator._handle_diagnostics_in_loop(mac, counters)
        return True

    coordinator.async_request_diagnostics = AsyncMock(side_effect=answer_second)

    with (
        patch(
            "custom_components.nwp500.coordinator._ON_DEMAND_READ_TIMEOUT",
            0.01,
        ),
        caplog.at_level(logging.DEBUG, logger="custom_components.nwp500"),
    ):
        assert await coordinator._async_read_diagnostics(MAC) is True

    assert coordinator.async_request_diagnostics.await_count == 2
    assert coordinator.device_diagnostics[MAC] == counters
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []
    assert MAC not in coordinator._diagnostics_waiters


@pytest.mark.asyncio
async def test_diagnostics_read_warns_when_every_attempt_is_lost(
    coordinator, caplog
):
    """A silent device is left to the next refresh, with one warning."""
    coordinator.async_request_diagnostics = AsyncMock(return_value=True)

    with (
        patch(
            "custom_components.nwp500.coordinator._ON_DEMAND_READ_TIMEOUT",
            0.01,
        ),
        caplog.at_level(logging.DEBUG, logger="custom_components.nwp500"),
    ):
        assert await coordinator._async_read_diagnostics(MAC) is False

    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1
    assert "did not report its installer diagnostics" in (
        warnings[0].getMessage()
    )
    assert MAC not in coordinator._diagnostics_waiters


@pytest.mark.asyncio
async def test_diagnostics_read_does_not_blame_the_device_for_a_lost_publish(
    coordinator, caplog
):
    """A request that never went out is not the device failing to answer."""
    coordinator.async_request_diagnostics = AsyncMock(return_value=False)

    with caplog.at_level(logging.DEBUG, logger="custom_components.nwp500"):
        assert await coordinator._async_read_diagnostics(MAC) is False

    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []
    assert coordinator.async_request_diagnostics.await_count == 1
    assert MAC not in coordinator._diagnostics_waiters


@pytest.mark.asyncio
async def test_recirculation_read_retries_a_dropped_reply(coordinator, caplog):
    """The recirculation schedule read shares the diagnostics failure."""
    coordinator.async_update_listeners = MagicMock()
    coordinator.hass.bus = MagicMock()
    schedule = {"reservation_use": 1, "reservation": [{"hour": 6}]}
    replies = iter([False, True])

    async def answer_second(mac):
        if next(replies):
            coordinator._handle_recirculation_schedule_in_loop(mac, schedule)
        return True

    coordinator.async_request_recirculation_schedule = AsyncMock(
        side_effect=answer_second
    )

    with (
        patch(
            "custom_components.nwp500.coordinator._ON_DEMAND_READ_TIMEOUT",
            0.01,
        ),
        caplog.at_level(logging.DEBUG, logger="custom_components.nwp500"),
    ):
        assert await coordinator._async_read_recirculation_schedule(MAC) is True

    assert coordinator.async_request_recirculation_schedule.await_count == 2
    assert coordinator.recirculation_schedules[MAC] == schedule
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []
    assert MAC not in coordinator._recirculation_waiters


@pytest.mark.asyncio
async def test_an_unsupported_recirculation_read_is_not_a_silent_device(
    coordinator, caplog
):
    """A device without recirculation scheduling is never asked at all.

    async_request_recirculation_schedule returns False for it, which must
    read as "nothing was published" rather than "the device ignored us" --
    otherwise every refresh cycle would warn about a device working
    exactly as intended.
    """
    coordinator.async_request_recirculation_schedule = AsyncMock(
        return_value=False
    )

    with caplog.at_level(logging.DEBUG, logger="custom_components.nwp500"):
        assert (
            await coordinator._async_read_recirculation_schedule(MAC) is False
        )

    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []
    assert coordinator.async_request_recirculation_schedule.await_count == 1


@pytest.mark.asyncio
async def test_a_failed_on_demand_read_does_not_break_the_refresh(
    coordinator, caplog
):
    """Best-effort: a publish failure is logged, and the next read still runs."""

    async def answer_recirculation(mac):
        coordinator._handle_recirculation_schedule_in_loop(
            mac, {"reservation": []}
        )
        return True

    coordinator.async_request_diagnostics = AsyncMock(
        side_effect=RuntimeError("boom")
    )
    coordinator.async_request_recirculation_schedule = AsyncMock(
        side_effect=answer_recirculation
    )

    await coordinator._async_request_on_demand_reads(MAC)

    coordinator.async_request_recirculation_schedule.assert_awaited_once_with(
        MAC
    )


@pytest.mark.asyncio
async def test_shutdown_clears_the_on_demand_stores(coordinator):
    coordinator.device_diagnostics[MAC] = {"ts_data": {}}
    coordinator.recirculation_schedules[MAC] = {"reservation": []}

    await coordinator.async_shutdown()

    assert coordinator.device_diagnostics == {}
    assert coordinator.recirculation_schedules == {}


def _monthly_energy_response(years: list[int]) -> dict:
    """A monthly-query reply: one entry per year, carrying no month."""
    return {
        "total": {"heat_pump_usage": 5},
        "usage": [{"year": year, "month": None, "data": []} for year in years],
    }


@pytest.mark.asyncio
async def test_fetch_energy_usage_monthly_returns_the_devices_reply(
    coordinator,
):
    """A per-year reply is matched to the years asked for."""
    response = _monthly_energy_response([2025, 2026])

    async def reply(mac, command, **kwargs):
        assert command == "request_energy_usage_monthly"
        assert kwargs == {"years": [2025, 2026]}
        coordinator._handle_energy_usage_in_loop(mac, response)
        return True

    coordinator.async_send_command = AsyncMock(side_effect=reply)

    assert (
        await coordinator.async_fetch_energy_usage_monthly(MAC, [2025, 2026])
        == response
    )
    assert coordinator._energy_request is None


@pytest.mark.asyncio
async def test_a_daily_reply_does_not_answer_a_monthly_request(coordinator):
    """The two queries share a handler; the period keeps them apart.

    A leftover daily reply for August covers (2026, 8), which a request
    for the whole of 2026 -- expecting (2026, 0) -- did not ask for.
    """

    async def wrong_kind(mac, command, **kwargs):
        coordinator._handle_energy_usage_in_loop(
            mac, _energy_response(2026, [8])
        )
        return True

    coordinator.async_send_command = AsyncMock(side_effect=wrong_kind)

    assert (
        await coordinator.async_fetch_energy_usage_monthly(
            MAC, [2026], timeout=0.01
        )
        is None
    )


@pytest.mark.asyncio
async def test_a_monthly_reply_does_not_answer_a_daily_request(coordinator):
    async def wrong_kind(mac, command, **kwargs):
        coordinator._handle_energy_usage_in_loop(
            mac, _monthly_energy_response([2026])
        )
        return True

    coordinator.async_send_command = AsyncMock(side_effect=wrong_kind)

    assert (
        await coordinator.async_fetch_energy_usage(MAC, 2026, [8], timeout=0.01)
        is None
    )


# ---------------------------------------------------------------------------
# 2026-11 review: a failed first MQTT connect, shutdown, telemetry
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_failed_mqtt_setup_is_retried_on_the_update_cycle(
    coordinator, mock_hass
):
    """The library only reconnects a client that once connected."""
    coordinator.auth_client = AsyncMock()
    coordinator.mqtt_manager = _make_disconnected_mqtt_manager()
    coordinator.mqtt_manager.setup = AsyncMock(return_value=False)
    coordinator._mqtt_started = False
    coordinator._async_start_mqtt_devices = AsyncMock()
    mock_hass.config.units.temperature_unit = "°F"
    coordinator.unit_system = "us_customary"

    with patch("nwp500.unit_system.set_unit_system"):
        await coordinator._async_update_data()
        # Within the minute: not tried again.
        await coordinator._async_update_data()
        assert coordinator.mqtt_manager.setup.await_count == 1
        coordinator._async_start_mqtt_devices.assert_not_awaited()

        coordinator._mqtt_setup_retry_at = 0.0
        coordinator.mqtt_manager.setup = AsyncMock(return_value=True)
        await coordinator._async_update_data()

    coordinator._async_start_mqtt_devices.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_refresh_after_shutdown_builds_no_clients(coordinator):
    coordinator._setup_clients = AsyncMock()
    await coordinator.async_shutdown()

    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()

    coordinator._setup_clients.assert_not_awaited()


def test_mqtt_telemetry_timeout_history_is_a_list(coordinator):
    """The timeout history is a list, which diagnostics redaction walks.

    A deque's repr would carry the device's MAC address past redaction.
    """
    coordinator._timeout_history.append({"device_mac": "AA:BB:CC:DD:EE:FF"})
    history = coordinator.get_mqtt_telemetry()["timeout_history"]
    assert isinstance(history, list)


@pytest.mark.parametrize(
    ("callback_name", "handler_name"),
    [
        ("_on_device_status_update", "_handle_status_update_in_loop"),
        ("_on_device_feature_update", "_handle_feature_update_in_loop"),
        ("_on_reservation_update", "_handle_reservation_update_in_loop"),
        ("_on_tou_update", "_handle_tou_update_in_loop"),
        ("_on_diagnostics", "_handle_diagnostics_in_loop"),
        (
            "_on_recirculation_schedule",
            "_handle_recirculation_schedule_in_loop",
        ),
        ("_on_energy_usage", "_handle_energy_usage_in_loop"),
    ],
)
def test_a_message_is_handled_as_it_arrives(
    coordinator, mock_hass, callback_name, handler_name
):
    """The library calls back on the event loop: no hop, no deferral."""
    payload = MagicMock(name="payload")
    with patch.object(coordinator, handler_name) as handler:
        getattr(coordinator, callback_name)(MAC, payload)

    handler.assert_called_once_with(MAC, payload)
    mock_hass.loop.call_soon_threadsafe.assert_not_called()


@pytest.mark.asyncio
async def test_cancelling_a_task_keeps_the_callers_own_cancellation():
    """A shutdown cancelled while it waits for a task is still cancelled."""
    import asyncio

    from custom_components.nwp500.coordinator import _async_cancel

    started = asyncio.Event()

    async def _stubborn() -> None:
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            started.set()
            await asyncio.sleep(3600)

    inner = asyncio.create_task(_stubborn())
    await asyncio.sleep(0)
    outer = asyncio.create_task(_async_cancel(inner))
    await started.wait()
    outer.cancel()
    with pytest.raises(asyncio.CancelledError):
        await outer
    inner.cancel()


@pytest.mark.asyncio
async def test_cancelling_a_task_ends_its_cancellation_there():
    import asyncio

    from custom_components.nwp500.coordinator import _async_cancel

    inner = asyncio.create_task(asyncio.sleep(3600))
    await asyncio.sleep(0)
    await _async_cancel(inner)
    assert inner.cancelled()
