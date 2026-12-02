"""Tests for entity.py module."""

from __future__ import annotations

import inspect
import time
from datetime import timedelta
from unittest.mock import MagicMock

from homeassistant.helpers import device_registry as dr

from custom_components.nwp500.const import STALE_DATA_THRESHOLD
from custom_components.nwp500.entity import NWP500Entity


class TestNWP500Entity:
    """Tests for NWP500Entity base class."""

    def test_entity_initialization(
        self,
        mock_coordinator: MagicMock,
        mock_device: MagicMock,
    ):
        """Test entity initialization."""
        mac_address = mock_device.device_info.mac_address
        entity = NWP500Entity(mock_coordinator, mac_address, mock_device)

        assert entity.coordinator == mock_coordinator
        assert entity.mac_address == mac_address
        assert entity.device == mock_device

    def test_device_info(
        self,
        mock_coordinator: MagicMock,
        mock_device: MagicMock,
    ):
        """Test device_info property."""
        mac_address = mock_device.device_info.mac_address
        entity = NWP500Entity(mock_coordinator, mac_address, mock_device)

        device_info = entity.device_info

        assert device_info is not None
        assert device_info["identifiers"] == {("nwp500", mac_address)}
        # Name includes location info: "Test Water Heater (Test City, CA)"
        assert "Test Water Heater" in device_info["name"]
        assert device_info["model"] == "NWP500"
        assert device_info["manufacturer"] == "Navien"

    def test_device_info_with_features(
        self,
        mock_coordinator: MagicMock,
        mock_device: MagicMock,
    ):
        """Test device_info property with device features."""
        mac_address = mock_device.device_info.mac_address

        # Mock device features
        mock_feature = MagicMock()
        mock_feature.controller_serial_number = "SN123456"
        mock_feature.controller_sw_version = "1.2.3"
        mock_feature.wifi_sw_version = "4.5.6"

        # Mock VolumeCode (just use the value directly as we use str())
        mock_feature.volume_code = 67

        mock_coordinator.device_features.get.return_value = mock_feature

        entity = NWP500Entity(mock_coordinator, mac_address, mock_device)
        device_info = entity.device_info

        assert device_info is not None
        assert device_info["model"] == "NWP500"
        assert device_info["manufacturer"] == "Navien"
        assert device_info["serial_number"] == "SN123456"
        assert device_info["hw_version"] == "67"
        assert device_info["sw_version"] == "1.2.3.4.5.6"
        assert (
            device_info["configuration_url"]
            == f"https://app.naviensmartcontrol.com/device/{mac_address}"
        )

    def test_device_info_partial_firmware(
        self,
        mock_coordinator: MagicMock,
        mock_device: MagicMock,
    ):
        """Test device_info with only controller firmware (no wifi)."""
        mac_address = mock_device.device_info.mac_address

        # Mock device features with only controller firmware
        mock_feature = MagicMock()
        mock_feature.controller_serial_number = "SN789"
        mock_feature.controller_sw_version = "2.0.0"
        mock_feature.wifi_sw_version = None
        mock_feature.volume_code = None
        mock_coordinator.device_features.get.return_value = mock_feature

        entity = NWP500Entity(mock_coordinator, mac_address, mock_device)
        device_info = entity.device_info

        assert device_info["model"] == "NWP500"  # No volume code
        assert device_info["sw_version"] == "2.0.0"  # Only controller version

    def test_status_property(
        self,
        mock_coordinator: MagicMock,
        mock_device: MagicMock,
        mock_device_status: MagicMock,
    ):
        """Test _status property returns device status."""
        mac_address = mock_device.device_info.mac_address
        entity = NWP500Entity(mock_coordinator, mac_address, mock_device)

        status = entity._status

        assert status == mock_device_status

    def test_status_property_missing_device(
        self,
        mock_coordinator: MagicMock,
        mock_device: MagicMock,
    ):
        """Test _status property returns None for missing device."""
        mac_address = "FF:FF:FF:FF:FF:FF"  # Non-existent device
        entity = NWP500Entity(mock_coordinator, mac_address, mock_device)

        status = entity._status

        assert status is None

    def test_get_status_attrs(
        self,
        mock_coordinator: MagicMock,
        mock_device: MagicMock,
        mock_device_status: MagicMock,
    ):
        """Test _get_status_attrs batch fetches attributes."""
        mac_address = mock_device.device_info.mac_address
        entity = NWP500Entity(mock_coordinator, mac_address, mock_device)

        attrs = entity._get_status_attrs(
            "dhw_temperature",
            "current_inst_power",
            "error_code",
        )

        assert attrs["dhw_temperature"] == 120.0
        assert attrs["current_inst_power"] == 1200
        assert attrs["error_code"] == 0

    def test_get_status_attrs_missing_attribute(
        self,
        mock_coordinator: MagicMock,
        mock_device: MagicMock,
        mock_device_status: MagicMock,
    ):
        """Test _get_status_attrs returns None for missing attrs."""
        mac_address = mock_device.device_info.mac_address
        entity = NWP500Entity(mock_coordinator, mac_address, mock_device)

        # Remove an attribute to test missing case
        delattr(mock_device_status, "dhw_temperature")

        attrs = entity._get_status_attrs("dhw_temperature", "error_code")

        assert attrs["dhw_temperature"] is None
        assert attrs["error_code"] == 0

    def test_get_status_attrs_no_status(
        self,
        mock_coordinator: MagicMock,
        mock_device: MagicMock,
    ):
        """Test _get_status_attrs returns empty dict when no status."""
        mac_address = "FF:FF:FF:FF:FF:FF"  # Non-existent device
        entity = NWP500Entity(mock_coordinator, mac_address, mock_device)

        attrs = entity._get_status_attrs("dhw_temperature", "error_code")

        # Should return dict with None values when status is None
        assert attrs["dhw_temperature"] is None
        assert attrs["error_code"] is None

    def test_an_unsent_recirculation_firmware_is_left_out(
        self, mock_coordinator: MagicMock, mock_device: MagicMock
    ):
        """The library's MISSING is truthy; it must not become a version."""
        from pydantic import MISSING

        mock_feature = MagicMock()
        mock_feature.recirc_sw_version = MISSING
        mock_coordinator.device_features.get.return_value = mock_feature

        entity = NWP500Entity(
            mock_coordinator, mock_device.device_info.mac_address, mock_device
        )

        assert "recirc_sw_version" not in entity._device_attributes()

    def test_extra_state_attributes_with_features(
        self,
        mock_coordinator: MagicMock,
        mock_device: MagicMock,
        mock_device_status: MagicMock,
    ):
        """The device attributes include the device's features."""
        mac_address = mock_device.device_info.mac_address

        # Mock device features with all attributes
        mock_feature = MagicMock()
        mock_feature.controller_sw_version = "1.2.3"
        mock_feature.controller_sw_code = "C123"
        mock_feature.panel_sw_version = "2.3.4"
        mock_feature.panel_sw_code = "P456"
        mock_feature.wifi_sw_version = "3.4.5"
        mock_feature.wifi_sw_code = "W789"
        mock_feature.recirc_sw_version = "4.5.6"
        mock_feature.hpwh_use = True
        mock_feature.recirculation_use = False
        mock_feature.dr_setting_use = True
        mock_feature.anti_legionella_setting_use = True
        mock_feature.freeze_protection_use = True
        mock_feature.smart_diagnostic_use = True
        mock_feature.dhw_temperature_min = 120
        mock_feature.dhw_temperature_max = 140
        mock_feature.temperature_type = "F"
        mock_feature.dhw_temperature_setting_use = True
        mock_feature.install_type = "Indoor"
        mock_feature.country_code = "US"

        mock_coordinator.device_features.get.return_value = mock_feature

        # Mock device location with all attributes
        mock_device.location.address = "123 Main St"
        mock_device.location.latitude = 37.7749
        mock_device.location.longitude = -122.4194

        entity = NWP500Entity(mock_coordinator, mac_address, mock_device)
        attrs = entity._device_attributes()

        # Verify firmware details
        assert attrs["controller_sw_version"] == "1.2.3"
        assert attrs["controller_sw_code"] == "C123"
        assert attrs["panel_sw_version"] == "2.3.4"
        assert attrs["panel_sw_code"] == "P456"
        assert attrs["wifi_sw_version"] == "3.4.5"
        assert attrs["wifi_sw_code"] == "W789"
        assert attrs["recirc_sw_version"] == "4.5.6"

        # Verify capabilities
        assert attrs["hpwh_use"] is True
        assert attrs["recirculation_use"] is False
        assert attrs["dr_setting_use"] is True

        # Verify operating limits
        assert attrs["dhw_temperature_min"] == 120
        assert attrs["dhw_temperature_max"] == 140

        # Verify installation info
        assert attrs["install_type"] == "Indoor"
        assert attrs["country_code"] == "US"

        # Location is account metadata and must never be exposed as entity
        # state; it belongs in diagnostics. See _device_attributes.
        for key in (
            "address",
            "city",
            "state_province",
            "latitude",
            "longitude",
            "altitude",
        ):
            assert key not in attrs

    def test_device_data_none_coordinator(
        self,
        mock_coordinator: MagicMock,
        mock_device: MagicMock,
    ):
        """Test device_data returns None when coordinator has no data."""
        mac_address = mock_device.device_info.mac_address
        mock_coordinator.data = None

        entity = NWP500Entity(mock_coordinator, mac_address, mock_device)

        assert entity.device_data is None

    def test_device_name_property(
        self,
        mock_coordinator: MagicMock,
        mock_device: MagicMock,
    ):
        """Test device_name property returns correct name."""
        mac_address = mock_device.device_info.mac_address
        entity = NWP500Entity(mock_coordinator, mac_address, mock_device)

        # Should return the device name from mock
        assert entity.device_name == "Test Water Heater"

        # Test fallback when device_name is None
        mock_device.device_info.device_name = None
        assert entity.device_name == "NWP500"


class TestRefreshedDeviceMetadata:
    """Entity attributes must follow the coordinator's current device.

    The device list is re-read periodically over REST; an entity that kept
    reading the object captured at platform setup would report the cloud's
    startup-time view forever.
    """

    def test_attributes_read_the_refreshed_device(
        self,
        mock_coordinator: MagicMock,
        mock_device: MagicMock,
    ):
        mac_address = mock_device.device_info.mac_address
        refreshed = MagicMock()
        refreshed.device_info.home_seq = 42
        refreshed.device_info.device_type = 52
        refreshed.device_info.connected = False
        refreshed.device_info.model_type_code = 7
        mock_coordinator.data[mac_address]["device"] = refreshed

        entity = NWP500Entity(mock_coordinator, mac_address, mock_device)
        attrs = entity._device_attributes()

        assert attrs["connected"] is False
        assert attrs["model_type_code"] == 7
        assert attrs["home_seq"] == 42

    def test_falls_back_to_the_entity_s_own_device(
        self,
        mock_coordinator: MagicMock,
        mock_device: MagicMock,
    ):
        """Coordinator data without a device entry must not raise."""
        mac_address = mock_device.device_info.mac_address
        mock_coordinator.data[mac_address].pop("device")
        mock_device.device_info.home_seq = 1

        entity = NWP500Entity(mock_coordinator, mac_address, mock_device)

        assert entity._device_attributes()["home_seq"] == 1


class TestDeviceModelId:
    """The device family code belongs in `model_id`, beside the model name.

    Home Assistant renders `model_id` next to `model` on the device card;
    the device reports the code as `UnitType`, e.g. NPF for a heat pump
    water heater.
    """

    def test_a_known_code_is_shown_by_name(
        self,
        mock_coordinator: MagicMock,
        mock_device: MagicMock,
    ):
        from nwp500.enums import UnitType

        mac_address = mock_device.device_info.mac_address
        feature = MagicMock()
        feature.model_type_code = UnitType.NPF
        mock_coordinator.device_features.get.return_value = feature

        entity = NWP500Entity(mock_coordinator, mac_address, mock_device)
        device_info = entity.device_info

        assert device_info is not None
        assert device_info["model_id"] == "NPF"
        # The human-readable name is unchanged.
        assert device_info["model"] == "NWP500"

    def test_an_unknown_code_is_shown_as_its_number(
        self,
        mock_coordinator: MagicMock,
        mock_device: MagicMock,
    ):
        """The library types this `UnitType | int`, so an int can arrive."""
        mac_address = mock_device.device_info.mac_address
        feature = MagicMock()
        feature.model_type_code = 999
        mock_coordinator.device_features.get.return_value = feature

        entity = NWP500Entity(mock_coordinator, mac_address, mock_device)
        device_info = entity.device_info

        assert device_info is not None
        assert device_info["model_id"] == "999"

    def test_no_features_yet_leaves_it_unset(
        self,
        mock_coordinator: MagicMock,
        mock_device: MagicMock,
    ):
        """Before the MQTT device-info response, there is no code to show."""
        mock_coordinator.device_features.get.return_value = None

        entity = NWP500Entity(
            mock_coordinator, mock_device.device_info.mac_address, mock_device
        )
        device_info = entity.device_info

        assert device_info is not None
        assert device_info["model_id"] is None


class TestAvailability:
    """Staleness is time since the heater's last status (2026-11 review).

    It used to count coordinator updates, which also come from schedules,
    replies and other heaters on the account.
    """

    @staticmethod
    def _entity(mock_coordinator, mock_device, *, silent_for: float):
        mac = mock_device.device_info.mac_address
        mock_coordinator.last_update_success = True
        mock_coordinator.update_interval = timedelta(seconds=30)
        mock_coordinator.data = {
            mac: {
                "device": mock_device,
                "last_update": time.time() - silent_for,
            }
        }
        return NWP500Entity(mock_coordinator, mac, mock_device)

    def test_many_updates_without_a_new_status_keep_it_available(
        self, mock_coordinator, mock_device
    ):
        entity = self._entity(mock_coordinator, mock_device, silent_for=20)
        entity.async_write_ha_state = MagicMock()
        for _ in range(20):
            entity._handle_coordinator_update()
        assert entity.available is True

    def test_silent_for_the_threshold_is_unavailable(
        self, mock_coordinator, mock_device
    ):
        entity = self._entity(
            mock_coordinator,
            mock_device,
            silent_for=STALE_DATA_THRESHOLD * 30 + 1,
        )
        assert entity.available is False

    def test_connection_telemetry_stays_available_when_silent(
        self, mock_coordinator, mock_device
    ):
        from custom_components.nwp500.sensor import (
            NWP500ConsecutiveTimeoutsSensor,
        )

        self._entity(mock_coordinator, mock_device, silent_for=86400)
        sensor = NWP500ConsecutiveTimeoutsSensor(
            mock_coordinator, mock_device.device_info.mac_address, mock_device
        )
        sensor.async_write_ha_state = MagicMock()
        for _ in range(10):
            sensor._handle_coordinator_update()
        assert sensor.available is True


def test_features_arriving_later_update_the_registry_device(
    mock_coordinator, mock_device
):
    """Home Assistant reads device_info only when the entity is added."""
    from unittest.mock import patch

    entity = NWP500Entity(
        mock_coordinator, mock_device.device_info.mac_address, mock_device
    )
    entity.hass = MagicMock()
    entity.async_write_ha_state = MagicMock()
    registry = MagicMock()
    features = MagicMock(
        controller_serial_number="SN1",
        controller_sw_version="1",
        wifi_sw_version="2",
        volume_code=None,
        model_type_code=None,
    )
    mock_coordinator.device_features.get.return_value = features
    with (
        patch.object(
            NWP500Entity,
            "device_entry",
            new_callable=lambda: property(lambda self: MagicMock(id="dev1")),
        ),
        patch(
            "custom_components.nwp500.entity.dr.async_get",
            return_value=registry,
        ),
    ):
        entity._handle_coordinator_update()

    registry.async_update_device.assert_called_once()
    args, kwargs = registry.async_update_device.call_args
    assert args == ("dev1",)
    assert kwargs["serial_number"] == "SN1"
    assert kwargs["sw_version"] == "1.2"
    # Left as the registry's own default: Home Assistant's sentinel.
    default = inspect.signature(dr.DeviceRegistry.async_update_device)
    assert kwargs["hw_version"] is default.parameters["hw_version"].default


def test_only_the_water_heater_carries_the_device_attributes(
    mock_coordinator, mock_device, mock_device_status
):
    """Every other entity's attributes are its own."""
    mac = mock_device.device_info.mac_address
    mock_coordinator.data = {
        mac: {"device": mock_device, "status": mock_device_status}
    }
    entity = NWP500Entity(mock_coordinator, mac, mock_device)
    assert entity.extra_state_attributes == {}


def test_the_recorder_keeps_none_of_the_device_attributes(
    mock_coordinator, mock_device, mock_device_status
):
    from custom_components.nwp500.entity import DEVICE_ATTRIBUTES
    from custom_components.nwp500.water_heater import NWP500WaterHeater

    mac = mock_device.device_info.mac_address
    mock_coordinator.data = {
        mac: {"device": mock_device, "status": mock_device_status}
    }
    entity = NWP500WaterHeater(mock_coordinator, mac, mock_device)
    assert set(entity._device_attributes()) <= DEVICE_ATTRIBUTES
    assert DEVICE_ATTRIBUTES <= entity._unrecorded_attributes
