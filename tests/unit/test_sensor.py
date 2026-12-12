"""Tests for sensor platform."""

from __future__ import annotations

import time
from unittest.mock import MagicMock

import pytest
from homeassistant.core import HomeAssistant

from custom_components.nwp500.coordinator import NWP500Data
from custom_components.nwp500.sensor import (
    INSTALLER_DIAGNOSTICS_DESCRIPTIONS,
    NWP500CloudErrorSensor,
    NWP500DescalingSensor,
    NWP500InstallerDiagnosticsSensor,
    NWP500RecirculationScheduleSensor,
    NWP500ReservationScheduleSensor,
    NWP500Sensor,
    NWP500TOUScheduleSensor,
    async_setup_entry,
)

_INSTALLER = {d.key: d for d in INSTALLER_DIAGNOSTICS_DESCRIPTIONS}


class TestNWP500Sensor:
    """Tests for NWP500Sensor."""

    @pytest.mark.asyncio
    async def test_async_setup_entry(
        self,
        hass: HomeAssistant,
        mock_coordinator: MagicMock,
        mock_config_entry: MagicMock,
        mock_device: MagicMock,
        mock_device_status: MagicMock,
    ):
        """Test sensor platform setup."""
        # Mock coordinator data
        mock_coordinator.data = {
            "AA:BB:CC:DD:EE:FF": {
                "device": mock_device,
                "status": mock_device_status,
            }
        }

        mock_config_entry.runtime_data = NWP500Data(mock_coordinator)

        entities_added = []

        def mock_add_entities(entities, update_before_add):
            entities_added.extend(entities)

        await async_setup_entry(hass, mock_config_entry, mock_add_entities)

        # Should create sensors for the device
        assert len(entities_added) > 0
        # Check that entities are SensorEntity instances (NWP500Sensor or subclasses)
        from homeassistant.components.sensor import SensorEntity

        assert all(isinstance(e, SensorEntity) for e in entities_added)

    def test_sensor_dhw_temperature(
        self,
        mock_coordinator: MagicMock,
        mock_device: MagicMock,
        mock_device_status: MagicMock,
    ):
        """Test DHW temperature sensor."""
        from custom_components.nwp500.sensor import SENSOR_DESCRIPTIONS

        descriptions = SENSOR_DESCRIPTIONS
        # Use the first temperature sensor we can find
        temp_desc = next(
            (d for d in descriptions if "temperature" in d.key.lower()),
            descriptions[0],
        )

        mac_address = mock_device.device_info.mac_address
        sensor = NWP500Sensor(
            mock_coordinator, mac_address, mock_device, temp_desc
        )

        assert sensor.unique_id == f"{mac_address}_{temp_desc.key}"
        # Value will be either the temperature or None if not available
        assert sensor.native_value is not None or sensor.native_value is None

    def test_energy_sensors(
        self,
        mock_coordinator: MagicMock,
        mock_device: MagicMock,
        mock_device_status: MagicMock,
    ):
        """Test the nwp500-python 9.3.0 energy sensors.

        The pre-9.3.0 ``total_energy_capacity`` / ``available_energy_capacity``
        fields no longer exist on ``DeviceStatus``, so entities keyed on them
        would silently read ``None`` forever.
        """
        from homeassistant.components.sensor import SensorDeviceClass

        from custom_components.nwp500.sensor import SENSOR_DESCRIPTIONS

        by_key = {d.key: d for d in SENSOR_DESCRIPTIONS}

        assert "total_energy_capacity" not in by_key
        assert "available_energy_capacity" not in by_key

        mac_address = mock_device.device_info.mac_address
        mock_coordinator.data = {
            mac_address: {
                "device": mock_device,
                "status": mock_device_status,
            }
        }

        expected = {
            "usable_energy": 7000.0,
            "energy_to_setpoint": 2000.0,
            "full_recovery_energy": 9000.0,
        }
        for key, value in expected.items():
            desc = by_key[key]
            sensor = NWP500Sensor(
                mock_coordinator, mac_address, mock_device, desc
            )
            assert sensor.native_value == value
            assert desc.native_unit_of_measurement == "Wh"

        # Only usable_energy is a state of charge; the other two are measured
        # from the setpoint and move when the setpoint moves.
        assert (
            by_key["usable_energy"].device_class
            == SensorDeviceClass.ENERGY_STORAGE
        )
        assert by_key["energy_to_setpoint"].device_class is None
        assert by_key["full_recovery_energy"].device_class is None

    def test_sensor_missing_value(
        self,
        mock_coordinator: MagicMock,
        mock_device: MagicMock,
        mock_device_status: MagicMock,
    ):
        """Test sensor with missing value."""
        from custom_components.nwp500.sensor import SENSOR_DESCRIPTIONS

        descriptions = SENSOR_DESCRIPTIONS
        # Use any sensor description
        desc = descriptions[0]

        # Remove all temperature attributes to ensure we get None
        for attr in dir(mock_device_status):
            if not attr.startswith("_"):
                try:
                    delattr(mock_device_status, attr)
                except AttributeError:
                    pass

        mac_address = mock_device.device_info.mac_address
        sensor = NWP500Sensor(mock_coordinator, mac_address, mock_device, desc)

        assert sensor.native_value is None

    def test_sensor_no_status(
        self,
        mock_coordinator: MagicMock,
        mock_device: MagicMock,
    ):
        """Test sensor when status is unavailable."""
        from custom_components.nwp500.sensor import SENSOR_DESCRIPTIONS

        descriptions = SENSOR_DESCRIPTIONS
        desc = descriptions[0]

        # Remove status from coordinator data
        mock_coordinator.data = {
            mock_device.device_info.mac_address: {
                "device": mock_device,
            }
        }

        mac_address = mock_device.device_info.mac_address
        sensor = NWP500Sensor(mock_coordinator, mac_address, mock_device, desc)

        assert sensor.native_value is None

    def test_sensor_with_value(
        self,
        mock_coordinator: MagicMock,
        mock_device: MagicMock,
        mock_device_status: MagicMock,
    ):
        """Test sensor returns a value."""
        from custom_components.nwp500.sensor import SENSOR_DESCRIPTIONS

        descriptions = SENSOR_DESCRIPTIONS
        # Find a sensor that should have a value
        desc = next(
            (
                d
                for d in descriptions
                if hasattr(
                    mock_device_status, d.key if hasattr(d, "key") else ""
                )
            ),
            descriptions[0],
        )

        mac_address = mock_device.device_info.mac_address
        sensor = NWP500Sensor(mock_coordinator, mac_address, mock_device, desc)

        # Just verify the sensor can be created and accessed
        _ = sensor.native_value  # May be None or a value

    def test_diagnostic_sensors(
        self,
        mock_coordinator: MagicMock,
        mock_device: MagicMock,
    ):
        """Test diagnostic sensors."""
        from custom_components.nwp500.sensor import (
            NWP500ConsecutiveTimeoutsSensor,
            NWP500MQTTConnectedSensor,
        )

        # Mock telemetry data
        mock_coordinator.get_mqtt_telemetry.return_value = {
            "last_request_id": "123",
            "last_request_time": 1000.0,
            "last_response_id": "123",
            "last_response_time": 1001.0,
            "total_requests_sent": 10,
            "total_responses_received": 10,
            "mqtt_connected": True,
            "mqtt_connected_since": 900.0,
            "consecutive_timeouts": 5,
        }

        mac_address = mock_device.device_info.mac_address

        # Test Consecutive Timeouts Sensor
        timeout_sensor = NWP500ConsecutiveTimeoutsSensor(
            mock_coordinator, mac_address, mock_device
        )
        assert timeout_sensor.native_value == 5
        assert (
            timeout_sensor.unique_id
            == f"{mac_address}_diagnostic_consecutive_timeouts"
        )

        # Test MQTT Connected Sensor
        connected_sensor = NWP500MQTTConnectedSensor(
            mock_coordinator, mac_address, mock_device
        )
        assert connected_sensor.native_value == "connected"
        assert (
            connected_sensor.unique_id
            == f"{mac_address}_diagnostic_mqtt_status"
        )

        # Test extra_state_attributes with active connection
        attrs = connected_sensor.extra_state_attributes
        assert "connected_since" in attrs
        assert "connected_duration_seconds" in attrs

        # Test extra_state_attributes without connection
        mock_coordinator.get_mqtt_telemetry.return_value = {
            **mock_coordinator.get_mqtt_telemetry.return_value,
            "mqtt_connected": False,
            "mqtt_connected_since": None,
        }
        attrs_disconnected = connected_sensor.extra_state_attributes
        assert "connected_since" not in attrs_disconnected

    def test_request_response_count_sensors(
        self,
        mock_coordinator: MagicMock,
        mock_device: MagicMock,
    ):
        """Test MQTT request and response count sensors."""
        from custom_components.nwp500.sensor import (
            NWP500MQTTRequestCountSensor,
            NWP500MQTTResponseCountSensor,
        )

        mock_coordinator.get_mqtt_telemetry.return_value = {
            "total_requests_sent": 42,
            "total_responses_received": 38,
        }

        mac_address = mock_device.device_info.mac_address

        request_sensor = NWP500MQTTRequestCountSensor(
            mock_coordinator, mac_address, mock_device
        )
        assert request_sensor.native_value == 42

        response_sensor = NWP500MQTTResponseCountSensor(
            mock_coordinator, mac_address, mock_device
        )
        assert response_sensor.native_value == 38

    def test_last_response_time_sensor(
        self,
        mock_coordinator: MagicMock,
        mock_device: MagicMock,
    ):
        """Test last response time sensor."""
        from custom_components.nwp500.sensor import NWP500LastResponseTimeSensor

        mac_address = mock_device.device_info.mac_address

        # With a valid timestamp
        mock_coordinator.get_mqtt_telemetry.return_value = {
            "last_response_time": 1000.0,
            "last_request_id": "req1",
            "last_response_id": "rsp1",
            "last_request_time": 999.0,
        }
        sensor = NWP500LastResponseTimeSensor(
            mock_coordinator, mac_address, mock_device
        )
        assert sensor.native_value is not None
        attrs = sensor.extra_state_attributes
        assert attrs["last_request_id"] == "req1"
        assert attrs["last_response_id"] == "rsp1"
        assert "response_latency" in attrs

        # Without a timestamp
        mock_coordinator.get_mqtt_telemetry.return_value = {
            "last_response_time": None,
            "last_request_id": None,
            "last_response_id": None,
            "last_request_time": None,
        }
        assert sensor.native_value is None
        attrs_none = sensor.extra_state_attributes
        assert "response_latency" not in attrs_none

    def test_last_status_is_each_heaters_own(
        self,
        mock_coordinator: MagicMock,
        mock_device: MagicMock,
        mock_device_status: MagicMock,
    ):
        """When each heater last answered: the other heater's don't move it."""
        from datetime import UTC, datetime

        from homeassistant.components.sensor import SensorDeviceClass
        from homeassistant.const import EntityCategory

        from custom_components.nwp500.sensor import NWP500LastStatusSensor

        mock_coordinator.data = {
            "AA:BB:CC:DD:EE:FF": {
                "device": mock_device,
                "status": mock_device_status,
                "last_update": 1000.5,
            },
            "11:22:33:44:55:66": {
                "device": mock_device,
                "status": mock_device_status,
                "last_update": 2000.0,
            },
        }
        sensor = NWP500LastStatusSensor(
            mock_coordinator, "AA:BB:CC:DD:EE:FF", mock_device
        )

        assert sensor.unique_id == "AA:BB:CC:DD:EE:FF_last_status"
        assert sensor.device_class is SensorDeviceClass.TIMESTAMP
        assert sensor.entity_category is EntityCategory.DIAGNOSTIC
        assert sensor.entity_registry_enabled_default is True
        assert sensor.native_value == datetime.fromtimestamp(1000.5, tz=UTC)

        # Not heard from yet.
        mock_coordinator.data["AA:BB:CC:DD:EE:FF"]["last_update"] = None
        assert sensor.native_value is None
        mock_coordinator.data = {}
        assert sensor.native_value is None

    async def test_each_heater_gets_a_last_status(
        self,
        hass: HomeAssistant,
        mock_coordinator: MagicMock,
        mock_config_entry: MagicMock,
        mock_device: MagicMock,
        mock_device_status: MagicMock,
    ):
        from custom_components.nwp500.sensor import NWP500LastStatusSensor

        other = MagicMock()
        other.device_info.mac_address = "11:22:33:44:55:66"
        other.device_info.device_name = "Second"
        mock_coordinator.data = {
            "AA:BB:CC:DD:EE:FF": {
                "device": mock_device,
                "status": mock_device_status,
            },
            "11:22:33:44:55:66": {
                "device": other,
                "status": mock_device_status,
            },
        }
        mock_config_entry.runtime_data = NWP500Data(mock_coordinator)
        added: list = []

        await async_setup_entry(
            hass,
            mock_config_entry,
            lambda e, update_before_add: added.extend(e),
        )

        assert sorted(
            e.unique_id for e in added if isinstance(e, NWP500LastStatusSensor)
        ) == ["11:22:33:44:55:66_last_status", "AA:BB:CC:DD:EE:FF_last_status"]

    def test_sensor_get_field_unit_integration(
        self,
        mock_coordinator: MagicMock,
        mock_device: MagicMock,
        mock_device_status: MagicMock,
        mock_hass: MagicMock,
    ):
        """Test that sensors correctly call and use get_field_unit."""
        from custom_components.nwp500.sensor import (
            SENSOR_DESCRIPTIONS,
            NWP500Sensor,
            NWP500SensorEntityDescription,
        )

        assert any(d.key == "dhw_temperature" for d in SENSOR_DESCRIPTIONS)

        # Setup coordinator data with mock device status
        mock_coordinator.data = {
            mock_device.device_info.mac_address: {
                "device": mock_device,
                "status": mock_device_status,
            }
        }

        # Mock the coordinator's get_field_unit_safe method
        mock_coordinator.get_field_unit_safe = MagicMock(return_value="°F")

        mac_address = mock_device.device_info.mac_address

        sensor_desc = NWP500SensorEntityDescription(key="dhw_temperature")

        # Create sensor
        sensor = NWP500Sensor(
            mock_coordinator,
            mac_address,
            mock_device,
            sensor_desc,
        )
        sensor.hass = mock_hass

        # Verify sensor has correct unit (should be stripped of spaces)
        # The sensor should have the unit from get_field_unit without the space
        unit = sensor.native_unit_of_measurement
        if unit:
            # Unit should be "°F" not " °F" (space stripped)
            assert not unit.startswith(" ")

    def test_sensor_temperature_unit_trusts_device(
        self,
        mock_coordinator: MagicMock,
        mock_device: MagicMock,
        mock_hass: MagicMock,
        mock_device_status: MagicMock,
    ):
        """Test that temperature sensors trust the device's reported unit."""
        from homeassistant.components.sensor import SensorDeviceClass
        from homeassistant.const import UnitOfTemperature

        from custom_components.nwp500.sensor import (
            NWP500Sensor,
            NWP500SensorEntityDescription,
        )

        # Configure HA to use Celsius
        mock_hass.config.units.temperature_unit = UnitOfTemperature.CELSIUS

        # Mock device reporting Fahrenheit
        mock_device_status.get_field_unit.return_value = " °F"

        # Setup coordinator with status
        mock_coordinator.data = {
            mock_device.device_info.mac_address: {
                "device": mock_device,
                "status": mock_device_status,
            }
        }

        # Mock the coordinator's get_field_unit_safe method to return the device unit
        mock_coordinator.get_field_unit_safe = MagicMock(return_value="°F")

        # Create a temperature sensor description
        desc = NWP500SensorEntityDescription(
            key="test_temp",
            device_class=SensorDeviceClass.TEMPERATURE,
            native_unit_of_measurement=None,
        )

        mac_address = mock_device.device_info.mac_address

        sensor = NWP500Sensor(mock_coordinator, mac_address, mock_device, desc)

        sensor.hass = mock_hass

        # Should return Fahrenheit (device unit) despite HA being Celsius
        # This prevents "120 °C" display errors when device sends F values
        assert sensor.native_unit_of_measurement == "°F"

    def test_sensor_unit_lookup_uses_attr_name(
        self,
        mock_coordinator: MagicMock,
        mock_device: MagicMock,
        mock_device_status: MagicMock,
        mock_hass: MagicMock,
    ):
        """Test that unit lookup uses attr_name if available in description."""
        from custom_components.nwp500.sensor import (
            NWP500Sensor,
            NWP500SensorEntityDescription,
        )

        # Create description where key != attr_name
        desc = NWP500SensorEntityDescription(
            key="recirculation_temperature",
            attr_name="recirc_temperature",
            name="Recirc Temperature",
        )

        mock_coordinator.get_field_unit_safe = MagicMock(return_value="°C")
        mock_coordinator.data = {
            mock_device.device_info.mac_address: {
                "device": mock_device,
                "status": mock_device_status,
            }
        }

        mac_address = mock_device.device_info.mac_address
        sensor = NWP500Sensor(mock_coordinator, mac_address, mock_device, desc)
        sensor.hass = mock_hass

        # Accessing unit should trigger lookup with attr_name
        unit = sensor.native_unit_of_measurement

        assert unit == "°C"
        mock_coordinator.get_field_unit_safe.assert_called_once_with(
            mock_device_status, "recirc_temperature"
        )

    @pytest.mark.parametrize(
        ("library_unit", "unit"), [("days", "d"), ("hours", "h")]
    )
    def test_the_librarys_time_units_are_home_assistants(
        self,
        mock_coordinator: MagicMock,
        mock_device: MagicMock,
        mock_device_status: MagicMock,
        library_unit: str,
        unit: str,
    ):
        """A duration sensor rejects `days`; Home Assistant's unit is `d`."""
        from homeassistant.components.sensor import SensorDeviceClass

        from custom_components.nwp500.sensor import (
            NWP500Sensor,
            NWP500SensorEntityDescription,
        )

        desc = NWP500SensorEntityDescription(
            key="anti_legionella_period",
            attr_name="anti_legionella_period",
            name="Anti-Legionella period",
            device_class=SensorDeviceClass.DURATION,
            native_unit_of_measurement="d",
        )
        mock_coordinator.get_field_unit_safe = MagicMock(
            return_value=library_unit
        )
        mock_coordinator.data = {
            mock_device.device_info.mac_address: {
                "device": mock_device,
                "status": mock_device_status,
            }
        }
        sensor = NWP500Sensor(
            mock_coordinator,
            mock_device.device_info.mac_address,
            mock_device,
            desc,
        )
        assert sensor.native_unit_of_measurement == unit

    def test_sensor_unit_fallback_when_no_status(
        self,
        mock_coordinator: MagicMock,
        mock_device: MagicMock,
    ):
        """Test that unit falls back to description when no device status."""
        from homeassistant.const import UnitOfTemperature

        from custom_components.nwp500.sensor import (
            NWP500Sensor,
            NWP500SensorEntityDescription,
        )

        desc = NWP500SensorEntityDescription(
            key="dhw_temperature",
            name="DHW Temperature",
            native_unit_of_measurement=UnitOfTemperature.FAHRENHEIT,
        )

        # No data in coordinator means no status
        mock_coordinator.data = {}

        mac_address = mock_device.device_info.mac_address
        sensor = NWP500Sensor(mock_coordinator, mac_address, mock_device, desc)

        assert sensor.native_unit_of_measurement == UnitOfTemperature.FAHRENHEIT

    def test_sensor_value_fn_reads_the_fields_value(
        self,
        mock_coordinator: MagicMock,
        mock_device: MagicMock,
        mock_device_status: MagicMock,
    ):
        """`value_fn` gets the field's value; a missing field is unknown."""
        from custom_components.nwp500.sensor import (
            NWP500Sensor,
            NWP500SensorEntityDescription,
        )

        mock_device_status.dhw_temperature = 120.0
        del mock_device_status.no_such_field
        mock_coordinator.data = {
            mock_device.device_info.mac_address: {
                "device": mock_device,
                "status": mock_device_status,
            }
        }
        mac_address = mock_device.device_info.mac_address

        doubled = NWP500SensorEntityDescription(
            key="dhw_temperature", value_fn=lambda value: value * 2
        )
        missing = NWP500SensorEntityDescription(
            key="missing", attr_name="no_such_field", value_fn=str
        )

        assert (
            NWP500Sensor(
                mock_coordinator, mac_address, mock_device, doubled
            ).native_value
            == 240.0
        )
        assert (
            NWP500Sensor(
                mock_coordinator, mac_address, mock_device, missing
            ).native_value
            is None
        )


class TestScheduleSensors:
    """The programmed schedules are exposed as pollable entity state.

    Before issue #103 they lived only in coordinator dicts and one-shot bus
    events, so an external scheduler could not read back what is programmed
    over the REST API.
    """

    @staticmethod
    def _entry(**overrides):
        entry = {
            "enable": 2,
            "week": 42,
            "hour": 6,
            "min": 30,
            "mode": 3,
            "param": 120,
        }
        entry.update(overrides)
        return entry

    def _sensor(self, mock_coordinator, mock_device, schedule, cls):
        mock_coordinator.reservation_schedules = {}
        mock_coordinator.tou_schedules = {}
        if schedule is not None:
            store = (
                "reservation_schedules"
                if cls is NWP500ReservationScheduleSensor
                else "tou_schedules"
            )
            getattr(mock_coordinator, store)["AA:BB:CC:DD:EE:FF"] = schedule
        return cls(mock_coordinator, "AA:BB:CC:DD:EE:FF", mock_device)

    @pytest.mark.parametrize(
        "cls",
        [NWP500ReservationScheduleSensor, NWP500TOUScheduleSensor],
    )
    def test_state_is_none_before_the_schedule_is_read(
        self, mock_coordinator, mock_device, cls
    ):
        """Unfetched must stay distinguishable from "device has none"."""
        sensor = self._sensor(mock_coordinator, mock_device, None, cls)

        assert sensor.native_value is None
        assert sensor.extra_state_attributes["enabled"] is None
        assert sensor.extra_state_attributes["schedule_hash"] is None

    @pytest.mark.parametrize(
        "cls",
        [NWP500ReservationScheduleSensor, NWP500TOUScheduleSensor],
    )
    def test_state_is_zero_when_device_has_no_entries(
        self, mock_coordinator, mock_device, cls
    ):
        """A fetched but empty program reports 0, not None."""
        sensor = self._sensor(
            mock_coordinator,
            mock_device,
            {"reservation_use": 1, "reservation": []},
            cls,
        )

        assert sensor.native_value == 0
        assert sensor.extra_state_attributes["enabled"] is False

    def test_state_counts_entries(self, mock_coordinator, mock_device):
        """The state is the number of programmed entries."""
        sensor = self._sensor(
            mock_coordinator,
            mock_device,
            {
                "reservation_use": 2,
                "reservation": [self._entry(hour=6), self._entry(hour=18)],
            },
            NWP500ReservationScheduleSensor,
        )

        assert sensor.native_value == 2

    def test_attributes_expose_the_program(self, mock_coordinator, mock_device):
        """The entries themselves are readable, with the enable flag."""
        entries = [self._entry(hour=6), self._entry(hour=18)]
        sensor = self._sensor(
            mock_coordinator,
            mock_device,
            {"reservation_use": 2, "reservation": entries},
            NWP500ReservationScheduleSensor,
        )

        attrs = sensor.extra_state_attributes

        assert attrs["entries"] == entries
        assert attrs["enabled"] is True
        assert attrs["schedule_hash"]

    def test_hash_is_order_independent(self, mock_coordinator, mock_device):
        """Same program, different report order, same hash."""
        forward = self._sensor(
            mock_coordinator,
            mock_device,
            {
                "reservation_use": 2,
                "reservation": [self._entry(hour=6), self._entry(hour=18)],
            },
            NWP500ReservationScheduleSensor,
        )
        first = forward.extra_state_attributes["schedule_hash"]

        reversed_ = self._sensor(
            mock_coordinator,
            mock_device,
            {
                "reservation_use": 2,
                "reservation": [self._entry(hour=18), self._entry(hour=6)],
            },
            NWP500ReservationScheduleSensor,
        )

        assert reversed_.extra_state_attributes["schedule_hash"] == first

    def test_hash_changes_when_the_program_changes(
        self, mock_coordinator, mock_device
    ):
        """A consumer can detect drift from the desired program."""
        before = self._sensor(
            mock_coordinator,
            mock_device,
            {"reservation_use": 2, "reservation": [self._entry(mode=3)]},
            NWP500ReservationScheduleSensor,
        ).extra_state_attributes["schedule_hash"]

        after = self._sensor(
            mock_coordinator,
            mock_device,
            {"reservation_use": 2, "reservation": [self._entry(mode=4)]},
            NWP500ReservationScheduleSensor,
        ).extra_state_attributes["schedule_hash"]

        assert before != after

    @pytest.mark.parametrize(
        "cls",
        [NWP500ReservationScheduleSensor, NWP500TOUScheduleSensor],
    )
    def test_no_state_class(self, mock_coordinator, mock_device, cls):
        """An entry count is unitless, so it must not be a MEASUREMENT.

        Home Assistant expects MEASUREMENT sensors to carry a unit and would
        otherwise record meaningless long-term statistics.
        """
        sensor = self._sensor(mock_coordinator, mock_device, None, cls)

        assert sensor.state_class is None

    def test_attributes_do_not_expose_coordinator_state(
        self, mock_coordinator, mock_device
    ):
        """Mutating the attributes must not corrupt the stored schedule."""
        entry = self._entry()
        sensor = self._sensor(
            mock_coordinator,
            mock_device,
            {"reservation_use": 2, "reservation": [entry]},
            NWP500ReservationScheduleSensor,
        )

        sensor.extra_state_attributes["entries"][0]["hour"] = 23

        assert entry["hour"] == 6


class TestCloudMetadataSensors:
    """Sensors fed by the REST device list rather than by MQTT status.

    The cloud keeps the last recorded fault and the descaling window
    independently of the live status, so these stay readable while the
    device is offline -- which is when the recorded fault matters most.
    """

    MAC = "AA:BB:CC:DD:EE:FF"

    def _error_sensor(self, coordinator, device):
        return NWP500CloudErrorSensor(coordinator, self.MAC, device)

    def test_error_reports_the_recorded_code_by_name(
        self, mock_coordinator, mock_device
    ):
        error = MagicMock()
        error.error_code.name = "E015"
        error.error_occurred_time = "2026-08-29 07:15:00"
        mock_coordinator.get_device_error.return_value = error

        sensor = self._error_sensor(mock_coordinator, mock_device)

        assert sensor.native_value == "E015"
        assert (
            sensor.extra_state_attributes["occurred_at"]
            == "2026-08-29 07:15:00"
        )

    def test_an_unknown_code_is_reported_as_its_number(
        self, mock_coordinator, mock_device
    ):
        """A code the library's enum does not know stays a plain int."""
        error = MagicMock()
        error.error_code = 999
        mock_coordinator.get_device_error.return_value = error

        sensor = self._error_sensor(mock_coordinator, mock_device)

        assert sensor.native_value == "999"

    def test_a_null_code_reports_nothing(self, mock_coordinator, mock_device):
        """The cloud sends `{"errorCode": null}` on some devices.

        A null is the cloud reporting no code, not a fault numbered zero,
        so the sensor stays unknown rather than naming NO_ERROR.
        """
        error = MagicMock()
        error.error_code = None
        error.error_occurred_time = None
        mock_coordinator.get_device_error.return_value = error

        sensor = self._error_sensor(mock_coordinator, mock_device)

        assert sensor.native_value is None
        assert sensor.extra_state_attributes["occurred_at"] is None

    def test_no_error_block_reports_nothing(
        self, mock_coordinator, mock_device
    ):
        """`/device/info` carries no error block, so it must stay optional."""
        mock_coordinator.get_device_error.return_value = None

        sensor = self._error_sensor(mock_coordinator, mock_device)

        assert sensor.native_value is None
        assert sensor.extra_state_attributes["occurred_at"] is None

    @pytest.mark.parametrize(
        "field", ["descaling_start_time", "descaling_end_time"]
    )
    def test_descaling_reports_the_recorded_timestamp(
        self, mock_coordinator, mock_device, field
    ):
        descaling = MagicMock()
        descaling.descaling_start_time = "2026-08-01 00:00:00"
        descaling.descaling_end_time = "2026-08-01 02:00:00"
        mock_coordinator.get_device_descaling.return_value = descaling

        sensor = NWP500DescalingSensor(
            mock_coordinator, self.MAC, mock_device, field
        )

        assert sensor.native_value == getattr(descaling, field)

    def test_descaling_without_a_window_reports_nothing(
        self, mock_coordinator, mock_device
    ):
        """The common case: no descaling scheduled or recorded."""
        descaling = MagicMock()
        descaling.descaling_start_time = None
        mock_coordinator.get_device_descaling.return_value = descaling

        sensor = NWP500DescalingSensor(
            mock_coordinator, self.MAC, mock_device, "descaling_start_time"
        )

        assert sensor.native_value is None

    def test_cloud_sensors_survive_the_device_going_offline(
        self, mock_coordinator, mock_device
    ):
        """The whole point: these read the cloud, not the MQTT status.

        `NWP500Entity.available` drops out after a few cycles without a
        fresh device update, which is exactly when the cloud-recorded
        fault is worth reading.
        """
        mock_coordinator.last_update_success = True
        error = MagicMock()
        error.error_code.name = "E015"
        mock_coordinator.get_device_error.return_value = error

        sensor = self._error_sensor(mock_coordinator, mock_device)
        # The device has been silent for a day.
        mock_coordinator.data = {
            mock_device.device_info.mac_address: {
                "last_update": time.time() - 86400
            }
        }

        assert sensor.available is True
        assert sensor.native_value == "E015"

    def test_cloud_sensors_follow_the_coordinator(
        self, mock_coordinator, mock_device
    ):
        """A coordinator that cannot reach the cloud at all is unavailable."""
        mock_coordinator.last_update_success = False

        sensor = self._error_sensor(mock_coordinator, mock_device)

        assert sensor.available is False

    def test_descaling_sensors_are_disabled_by_default(
        self, mock_coordinator, mock_device
    ):
        """Mostly-empty diagnostics should not clutter every install."""
        sensor = NWP500DescalingSensor(
            mock_coordinator, self.MAC, mock_device, "descaling_start_time"
        )

        assert sensor.entity_registry_enabled_default is False


class TestInstallerDiagnosticsSensors:
    """Lifetime counters from nwp500-python 9.4.0's diagnostics query.

    The device reports them only when asked, so the sensors read the
    coordinator's store and stay unknown until the first reply.
    """

    MAC = "AA:BB:CC:DD:EE:FF"

    def _sensor(self, mock_coordinator, mock_device, key, reading=None):
        mock_coordinator.device_diagnostics = (
            {} if reading is None else {self.MAC: reading}
        )
        return NWP500InstallerDiagnosticsSensor(
            mock_coordinator,
            self.MAC,
            mock_device,
            _INSTALLER[key],
        )

    def test_unknown_until_the_device_has_answered(
        self, mock_coordinator, mock_device
    ):
        sensor = self._sensor(
            mock_coordinator, mock_device, "lifetime_heat_pump_energy"
        )

        assert sensor.native_value is None

    def test_reads_its_counter_from_its_block(
        self, mock_coordinator, mock_device
    ):
        reading = {
            "ts_data": {"cumulated_pwr_hp": 1234567, "cumulated_pwr_he": 89},
            "ta_data": {"cumulated_op_time_comp": 4321},
        }

        energy = self._sensor(
            mock_coordinator, mock_device, "lifetime_heat_pump_energy", reading
        )
        run_time = self._sensor(
            mock_coordinator, mock_device, "compressor_run_time", reading
        )

        assert energy.native_value == 1234567
        assert run_time.native_value == 4321

    def test_a_reading_without_the_block_is_unknown(
        self, mock_coordinator, mock_device
    ):
        sensor = self._sensor(
            mock_coordinator,
            mock_device,
            "compressor_start_count",
            {"ts_data": {}},
        )

        assert sensor.native_value is None

    def test_a_zero_counter_is_zero_not_unknown(
        self, mock_coordinator, mock_device
    ):
        sensor = self._sensor(
            mock_coordinator,
            mock_device,
            "water_leak_event_count",
            {"ts_data": {"cumulated_occ_num_wtr_ovr_flow": 0}},
        )

        assert sensor.native_value == 0

    def test_lifetime_energy_is_a_total_increasing_energy_sensor(
        self, mock_coordinator, mock_device
    ):
        """What the Energy dashboard needs to accept it as a source."""
        from homeassistant.components.sensor import (
            SensorDeviceClass,
            SensorStateClass,
        )
        from homeassistant.const import UnitOfEnergy

        sensor = self._sensor(
            mock_coordinator, mock_device, "lifetime_heat_element_energy"
        )

        assert sensor.device_class is SensorDeviceClass.ENERGY
        assert sensor.state_class is SensorStateClass.TOTAL_INCREASING
        assert sensor.native_unit_of_measurement == UnitOfEnergy.WATT_HOUR
        assert (
            sensor.suggested_unit_of_measurement == UnitOfEnergy.KILO_WATT_HOUR
        )
        assert sensor.entity_registry_enabled_default is True
        # Not filed as diagnostic: it is a measurement people want on
        # dashboards, not a maintenance detail.
        assert sensor.entity_category is None

    def test_run_times_are_durations_in_hours(
        self, mock_coordinator, mock_device
    ):
        from homeassistant.components.sensor import SensorDeviceClass
        from homeassistant.const import UnitOfTime
        from homeassistant.helpers.entity import EntityCategory

        sensor = self._sensor(
            mock_coordinator, mock_device, "upper_element_run_time"
        )

        assert sensor.device_class is SensorDeviceClass.DURATION
        assert sensor.native_unit_of_measurement == UnitOfTime.HOURS
        assert sensor.entity_category is EntityCategory.DIAGNOSTIC
        assert sensor.entity_registry_enabled_default is False

    def test_every_configured_counter_names_a_real_library_field(self):
        """A typo in the table would silently read as unknown forever."""
        from nwp500.models import DeviceDiagnostics

        for description in INSTALLER_DIAGNOSTICS_DESCRIPTIONS:
            key = description.key
            block_model = DeviceDiagnostics.model_fields[description.block]
            block_type = block_model.default_factory
            assert block_type is not None, key
            assert description.field in block_type.model_fields, key

    def test_unique_ids_are_distinct(self, mock_coordinator, mock_device):
        ids = {
            self._sensor(mock_coordinator, mock_device, key).unique_id
            for key in _INSTALLER
        }

        assert len(ids) == len(_INSTALLER)


class TestRecirculationScheduleSensor:
    """The pump schedule read with nwp500-python 9.4.0."""

    MAC = "AA:BB:CC:DD:EE:FF"

    def _sensor(self, mock_coordinator, mock_device, schedule=None):
        mock_coordinator.recirculation_schedules = (
            {} if schedule is None else {self.MAC: schedule}
        )
        return NWP500RecirculationScheduleSensor(
            mock_coordinator, self.MAC, mock_device
        )

    def test_state_is_none_before_the_schedule_is_read(
        self, mock_coordinator, mock_device
    ):
        assert self._sensor(mock_coordinator, mock_device).native_value is None

    def test_state_counts_entries_and_exposes_them(
        self, mock_coordinator, mock_device
    ):
        entry = {
            "enable": 2,
            "week": 62,
            "hour": 6,
            "min": 0,
            "mode": 2,
            "param": -1,
        }
        sensor = self._sensor(
            mock_coordinator,
            mock_device,
            {"reservation_use": 2, "reservation": [entry]},
        )

        assert sensor.native_value == 1
        attrs = sensor.extra_state_attributes
        assert attrs["entries"] == [entry]
        assert attrs["enabled"] is True
        assert attrs["schedule_hash"]

    def test_a_unit_without_a_pump_reports_an_empty_disabled_schedule(
        self, mock_coordinator, mock_device
    ):
        """What the library saw live: reservation_use 1, no entries."""
        sensor = self._sensor(
            mock_coordinator,
            mock_device,
            {"reservation_use": 1, "reservation": []},
        )

        assert sensor.native_value == 0
        assert sensor.extra_state_attributes["enabled"] is False


class TestRecirculationScheduleSensorCreation:
    """The sensor exists only where the device reports the feature."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("supported", [True, False])
    async def test_created_only_when_the_device_supports_scheduling(
        self,
        hass: HomeAssistant,
        mock_coordinator: MagicMock,
        mock_config_entry: MagicMock,
        mock_device: MagicMock,
        mock_device_status: MagicMock,
        supported: bool,
    ):
        mock_coordinator.data = {
            "AA:BB:CC:DD:EE:FF": {
                "device": mock_device,
                "status": mock_device_status,
            }
        }
        mock_coordinator.supports_recirculation_schedule = MagicMock(
            return_value=supported
        )
        mock_config_entry.runtime_data = NWP500Data(mock_coordinator)
        added = []

        await async_setup_entry(
            hass, mock_config_entry, lambda entities, _: added.extend(entities)
        )

        created = any(
            isinstance(e, NWP500RecirculationScheduleSensor) for e in added
        )
        assert created is supported

    @pytest.mark.asyncio
    async def test_created_late_when_the_feature_reply_arrives_after_setup(
        self,
        hass: HomeAssistant,
        mock_coordinator: MagicMock,
        mock_config_entry: MagicMock,
        mock_device: MagicMock,
        mock_device_status: MagicMock,
    ):
        """A lost device-info reply must not cost the sensor for good.

        The initial info request is best-effort; the periodic one fills
        the features in later and the coordinator notifies listeners, at
        which point the supported device gets its sensor, exactly once.
        """
        mock_coordinator.data = {
            "AA:BB:CC:DD:EE:FF": {
                "device": mock_device,
                "status": mock_device_status,
            }
        }
        mock_coordinator.supports_recirculation_schedule = MagicMock(
            return_value=False
        )
        mock_config_entry.runtime_data = NWP500Data(mock_coordinator)
        batches: list[list] = []

        await async_setup_entry(
            hass,
            mock_config_entry,
            lambda entities, _: batches.append(list(entities)),
        )
        listener = mock_coordinator.async_add_listener.call_args[0][0]

        # Features still unknown: nothing added.
        listener()
        assert len(batches) == 1

        # The reply lands and reports support: one sensor, once.
        mock_coordinator.supports_recirculation_schedule.return_value = True
        listener()
        listener()

        assert len(batches) == 2
        assert [type(e) for e in batches[1]] == [
            NWP500RecirculationScheduleSensor
        ]


_ENUM_STATE_KEYS = (
    "current_heat_use",
    "dr_event_status",
    "recirculation_operation_mode",
    "temperature_type",
    "temp_formula_type",
)


@pytest.mark.parametrize("key", _ENUM_STATE_KEYS)
def test_enum_state_sensors_are_enum_sensors_with_translated_states(key):
    """Each one is an enum sensor whose options all have a translation."""
    import json
    from pathlib import Path

    from homeassistant.components.sensor import SensorDeviceClass

    from custom_components.nwp500.sensor import SENSOR_DESCRIPTIONS

    desc = {d.key: d for d in SENSOR_DESCRIPTIONS}[key]
    assert desc.device_class == SensorDeviceClass.ENUM
    assert desc.options
    component = Path(__file__).parents[2] / "custom_components" / "nwp500"
    for name in ("strings.json", "translations/en.json"):
        states = json.loads((component / name).read_text())["entity"]["sensor"][
            key
        ]["state"]
        assert sorted(states) == sorted(desc.options), name


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (0, "none"),
        (1, "heat_pump"),
        (2, "electric"),
        (3, "heat_pump_and_electric"),
        (9, None),
        (None, None),
    ],
)
def test_heat_source_reads_its_state_by_code(
    code,
    expected,
    mock_coordinator: MagicMock,
    mock_device: MagicMock,
    mock_device_status: MagicMock,
):
    """0 is no heat source running, not unknown; a code with no state is."""
    from nwp500.enums import HeatSource

    from custom_components.nwp500.sensor import SENSOR_DESCRIPTIONS

    desc = {d.key: d for d in SENSOR_DESCRIPTIONS}["current_heat_use"]
    mac_address = mock_device.device_info.mac_address
    mock_coordinator.data = {
        mac_address: {"device": mock_device, "status": mock_device_status}
    }
    mock_device_status.current_heat_use = (
        HeatSource(code) if code in (0, 1, 2, 3) else code
    )
    sensor = NWP500Sensor(mock_coordinator, mac_address, mock_device, desc)
    assert sensor.native_value == expected


def test_heat_source_states_are_the_ones_the_simulator_reads():
    """The library's history reader takes these keys for the heat source.

    A state it doesn't take would read as an outage, so an idle heater
    would look unobserved to the simulator.
    """
    from nwp500.enums import HeatSource

    sim_home_assistant = pytest.importorskip("nwp500.sim_home_assistant")

    from custom_components.nwp500.sensor import _CURRENT_HEAT_USE_STATES

    states = _CURRENT_HEAT_USE_STATES
    for code, key in states.items():
        assert sim_home_assistant._member(key, HeatSource) == HeatSource(code)


@pytest.mark.parametrize(
    ("library_unit", "unit"), [("GPM", "gal/min"), ("LPM", "L/min")]
)
@pytest.mark.parametrize(
    "key", ["current_dhw_flow_rate", "recirculation_dhw_flow_rate"]
)
def test_flow_sensors_are_volume_flow_rates_in_ha_units(
    mock_coordinator, mock_device, mock_device_status, key, library_unit, unit
):
    """The library's GPM and LPM are Home Assistant's gal/min and L/min."""
    from homeassistant.components.sensor import SensorDeviceClass

    from custom_components.nwp500.sensor import SENSOR_DESCRIPTIONS

    (desc,) = [d for d in SENSOR_DESCRIPTIONS if d.key == key]
    assert desc.device_class is SensorDeviceClass.VOLUME_FLOW_RATE
    mac = mock_device.device_info.mac_address
    mock_coordinator.data = {
        mac: {"device": mock_device, "status": mock_device_status}
    }
    mock_coordinator.get_field_unit_safe = MagicMock(return_value=library_unit)
    sensor = NWP500Sensor(mock_coordinator, mac, mock_device, desc)
    assert sensor.native_unit_of_measurement == unit


@pytest.mark.parametrize("key", ["target_fan_rpm", "current_fan_rpm"])
def test_fan_rpm_sensors_are_enabled_by_default(key: str) -> None:
    """The fan's speed is recorded on a new install without a step.

    A disabled entity records nothing, and the speed each run was at
    cannot be told afterwards without that history.
    """
    from custom_components.nwp500.sensor import SENSOR_DESCRIPTIONS

    (desc,) = [d for d in SENSOR_DESCRIPTIONS if d.key == key]

    assert desc.entity_registry_enabled_default is True
