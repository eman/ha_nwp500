"""Recirculation entities exist only on heaters with the module."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pydantic import MISSING

from custom_components.nwp500 import binary_sensor, sensor
from custom_components.nwp500.const import DOMAIN
from custom_components.nwp500.coordinator import NWP500Data
from custom_components.nwp500.entity import is_recirculation_key, sent

MAC = "AA:BB:CC:DD:EE:FF"

# Each platform's module and the recirculation keys it describes.
PLATFORMS = {
    "sensor": (
        sensor,
        {
            d.key
            for d in (
                *sensor.SENSOR_DESCRIPTIONS,
                *sensor.INSTALLER_DIAGNOSTICS_DESCRIPTIONS,
            )
            if is_recirculation_key(d.key)
        },
    ),
    "binary_sensor": (
        binary_sensor,
        {
            d.key
            for d in binary_sensor.BINARY_SENSOR_DESCRIPTIONS
            if is_recirculation_key(d.key)
        },
    ),
}


def _keys(entities) -> set[str]:
    return {
        e.entity_description.key
        for e in entities
        if hasattr(e, "entity_description")
    }


def _recirculation_keys(entities) -> set[str]:
    return {k for k in _keys(entities) if is_recirculation_key(k)}


@pytest.fixture
def setup(
    mock_coordinator: MagicMock,
    mock_config_entry: MagicMock,
    mock_device: MagicMock,
    mock_device_status: MagicMock,
):
    """One heater; supports_recirculation and schedule support settable."""
    mock_coordinator.data = {
        MAC: {"device": mock_device, "status": mock_device_status}
    }
    mock_coordinator.supports_recirculation = MagicMock(return_value=None)
    mock_coordinator.supports_recirculation_schedule = MagicMock(
        return_value=False
    )
    mock_config_entry.runtime_data = NWP500Data(mock_coordinator)
    return mock_coordinator, mock_config_entry


def test_every_recirculation_field_has_a_recirculation_key():
    """The key prefix is what gates an entity and finds its leftovers."""
    descriptions = (
        *sensor.SENSOR_DESCRIPTIONS,
        *sensor.INSTALLER_DIAGNOSTICS_DESCRIPTIONS,
        *binary_sensor.BINARY_SENSOR_DESCRIPTIONS,
    )
    for description in descriptions:
        field = getattr(description, "field", "") or ""
        if "recirc" in field or "recirc" in description.key:
            assert is_recirculation_key(description.key), description.key
    assert PLATFORMS["sensor"][1]
    assert PLATFORMS["binary_sensor"][1]


@pytest.mark.asyncio
@pytest.mark.parametrize("platform", list(PLATFORMS))
@pytest.mark.parametrize(
    ("supported", "created"), [(True, True), (False, False), (None, False)]
)
async def test_created_only_on_a_heater_with_the_module(
    hass: HomeAssistant, setup, platform, supported, created
):
    coordinator, entry = setup
    coordinator.supports_recirculation.return_value = supported
    module, recirculation_keys = PLATFORMS[platform]
    added = []

    await module.async_setup_entry(
        hass, entry, lambda entities, _: added.extend(entities)
    )

    assert _recirculation_keys(added) == (
        recirculation_keys if created else set()
    )
    # The heater's other entities do not depend on the module.
    assert _keys(added) - recirculation_keys


@pytest.mark.asyncio
@pytest.mark.parametrize("platform", list(PLATFORMS))
async def test_created_late_when_the_features_arrive_after_setup(
    hass: HomeAssistant, setup, platform
):
    coordinator, entry = setup
    module, recirculation_keys = PLATFORMS[platform]
    batches: list[list] = []

    await module.async_setup_entry(
        hass, entry, lambda entities, _: batches.append(list(entities))
    )
    listeners = [
        call.args[0] for call in coordinator.async_add_listener.call_args_list
    ]

    def notify() -> None:
        for listener in listeners:
            listener()

    # Features still unknown: nothing added.
    notify()
    assert len(batches) == 1

    # The reply lands and reports the module: added once.
    coordinator.supports_recirculation.return_value = True
    notify()
    notify()

    assert len(batches) == 2
    assert _recirculation_keys(batches[1]) == recirculation_keys


@pytest.mark.asyncio
@pytest.mark.parametrize("platform", list(PLATFORMS))
async def test_leftover_entries_are_removed_on_a_heater_without_it(
    hass: HomeAssistant, setup, platform
):
    """Entities an earlier version created do not linger unprovided."""
    coordinator, entry = setup
    coordinator.supports_recirculation.return_value = False
    module, recirculation_keys = PLATFORMS[platform]
    hass.config_entries._entries[entry.entry_id] = entry  # noqa: SLF001
    registry = er.async_get(hass)
    unique_ids = {
        f"{MAC}_{key}"
        if platform == "binary_sensor"
        or key in {d.key for d in sensor.SENSOR_DESCRIPTIONS}
        else f"{MAC}_diagnostic_{key}"
        for key in recirculation_keys
    }
    if platform == "sensor":
        unique_ids.add(f"{MAC}_diagnostic_recirculation_schedule")
    kept = f"{MAC}_tou_status"
    for unique_id in {*unique_ids, kept}:
        registry.async_get_or_create(
            platform, DOMAIN, unique_id, config_entry=entry
        )

    await module.async_setup_entry(hass, entry, lambda *_: None)

    remaining = {
        e.unique_id
        for e in er.async_entries_for_config_entry(registry, entry.entry_id)
    }
    assert remaining == {kept}


def test_an_unsent_field_is_unknown(
    mock_coordinator: MagicMock,
    mock_device: MagicMock,
    mock_device_status: MagicMock,
):
    """The library leaves an unsent recirculation field as MISSING."""
    mock_coordinator.data = {
        MAC: {"device": mock_device, "status": mock_device_status}
    }
    mock_device_status.recirc_temperature = MISSING
    mock_device_status.recirc_operation_mode = MISSING
    mock_device_status.recirc_pump_operation_status = MISSING
    sensors = {d.key: d for d in sensor.SENSOR_DESCRIPTIONS}
    binary = {d.key: d for d in binary_sensor.BINARY_SENSOR_DESCRIPTIONS}

    for key in ("recirculation_temperature", "recirculation_operation_mode"):
        entity = sensor.NWP500Sensor(
            mock_coordinator, MAC, mock_device, sensors[key]
        )
        assert entity.native_value is None, key
    pump = binary_sensor.NWP500BinarySensor(
        mock_coordinator,
        MAC,
        mock_device,
        binary["recirculation_pump_operation_status"],
    )
    assert pump.is_on is None
    assert sent(MISSING) is None
    assert sent(0) == 0


def test_a_heater_without_the_module_parses_and_reads_unknown(
    mock_coordinator: MagicMock, mock_device: MagicMock
):
    """#304: a heater that leaves out every recirc key.

    A real status and feature, with those keys removed, go through the
    library and the integration's sensors as unknown, not as an error.
    """
    import json
    from pathlib import Path

    from nwp500.models import DeviceFeature, DeviceStatus

    fixtures = Path(__file__).parent.parent / "fixtures" / "simulator"

    def without_recirc(name: str) -> dict:
        raw = json.loads((fixtures / name).read_text())
        return {k: v for k, v in raw.items() if not k.startswith("recirc")}

    status = DeviceStatus.model_validate(without_recirc("device_status.json"))
    feature = DeviceFeature.model_validate(
        without_recirc("device_feature.json")
    )
    feature.model_dump()
    mock_coordinator.data = {MAC: {"device": mock_device, "status": status}}

    for description in sensor.SENSOR_DESCRIPTIONS:
        if not is_recirculation_key(description.key):
            continue
        entity = sensor.NWP500Sensor(
            mock_coordinator, MAC, mock_device, description
        )
        assert entity.native_value is None, description.key
    for description in binary_sensor.BINARY_SENSOR_DESCRIPTIONS:
        if is_recirculation_key(description.key):
            entity = binary_sensor.NWP500BinarySensor(
                mock_coordinator, MAC, mock_device, description
            )
            assert entity.is_on is None, description.key
