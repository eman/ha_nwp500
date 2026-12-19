"""The simulator's set-up hook, its off path, removal and its service."""

from __future__ import annotations

import asyncio
import importlib.util
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant.common import MockConfigEntry

from custom_components.nwp500 import (
    _async_enable_simulator_inputs,
    _async_remove_retired_simulator_entities,
    async_reload_entry,
    async_remove_entry,
    async_setup_entry,
)
from custom_components.nwp500.const import DOMAIN
from custom_components.nwp500.coordinator import NWP500Data
from custom_components.nwp500.services import (
    NWP500ServiceHandler,
)
from custom_components.nwp500.simulator_deps import DepsResult

MAC = "AA:BB:CC:DD:EE:FF"

# For the tests that patch the simulator package, which imports pandas.
needs_sim = pytest.mark.skipif(
    importlib.util.find_spec("pandas") is None,
    reason="the simulator's packages are not installed",
)
_PLATFORMS = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.WATER_HEATER,
    Platform.SWITCH,
    Platform.NUMBER,
]
# With the simulator on: its Calibrate simulator button too.
_SIMULATOR_PLATFORMS = [*_PLATFORMS, Platform.BUTTON]

# Everything the simulator imports that an install without it may lack.
_HEAVY = (
    "custom_components.nwp500.simulator",
    "custom_components.nwp500.simulator.runner",
    "custom_components.nwp500.simulator.sensor",
    "custom_components.nwp500.simulator.service",
    "custom_components.nwp500.simulator.ha_client",
    "nwp500.sim",
    "nwp500.sim_adapters",
    "nwp500.sim_live",
    "nwp500.sim_home_assistant",
    "numpy",
    "pandas",
    "scipy",
)


@pytest.fixture(autouse=True)
def _no_registry_on_mock_hass():
    """No registry for set-up to enable the simulator's inputs in.

    A mock `hass` has none; the enabling is tested on its own.
    """
    with (
        patch("custom_components.nwp500._async_enable_simulator_inputs") as e,
        patch(
            "custom_components.nwp500._async_remove_retired_simulator_entities"
        ) as r,
    ):
        yield e, r


def _hass_for_setup() -> MagicMock:
    mock_hass = MagicMock()
    mock_hass.data = {}
    mock_hass.config_entries.async_forward_entry_setups = AsyncMock()
    mock_hass.services.has_service = MagicMock(return_value=False)
    mock_hass.services.async_register = MagicMock()

    async def import_job(target, *args):
        return target(*args)

    mock_hass.async_add_import_executor_job = import_job
    return mock_hass


def _entry(options: dict) -> MagicMock:
    entry = MagicMock()
    entry.entry_id = "test_entry"
    entry.options = options
    return entry


def _capture_background(entry: MagicMock) -> list:
    """The coroutines set-up starts in the background, not yet run."""
    started: list = []

    def create(hass, target, name):
        started.append(target)
        return MagicMock()

    entry.async_create_background_task = MagicMock(side_effect=create)
    return started


@pytest.mark.asyncio
@pytest.mark.parametrize("options", [{}, {"simulator_enabled": False}])
async def test_setup_with_the_simulator_off_imports_nothing_of_it(
    options, _no_registry_on_mock_hass
):
    """With it off, nothing of the simulator or its packages is imported.

    Each of them raises on import here. Nor are its inputs enabled or its
    retired entities removed.
    """
    mock_hass = _hass_for_setup()
    mock_entry = _entry(options)
    started = _capture_background(mock_entry)

    with (
        patch.dict(sys.modules, dict.fromkeys(_HEAVY)),
        patch("custom_components.nwp500.NWP500DataUpdateCoordinator") as cls,
        patch("custom_components.nwp500.ir") as issues,
        patch(
            "custom_components.nwp500._async_remove_simulator_leftovers",
            AsyncMock(),
        ) as remove,
    ):
        cls.return_value.async_config_entry_first_refresh = AsyncMock()

        assert await async_setup_entry(mock_hass, mock_entry) is True

    mock_hass.config_entries.async_forward_entry_setups.assert_awaited_once_with(
        mock_entry, _PLATFORMS
    )
    assert mock_entry.runtime_data.platforms == _PLATFORMS
    assert mock_entry.runtime_data.simulator_start is None
    assert started == []
    enable, retire = _no_registry_on_mock_hass
    enable.assert_not_called()
    retire.assert_not_called()
    if options:
        # Switched off: what it left goes, even if no reload removed it.
        remove.assert_awaited_once_with(mock_hass, mock_entry.entry_id)
    else:
        # Never switched on: nothing of it is touched, not even its
        # Repairs issue.
        remove.assert_not_awaited()
        looked_up = issues.async_get.return_value.async_get_issue.call_args_list
        assert (
            call(DOMAIN, "simulator_start_failed_test_entry") not in looked_up
        )


@needs_sim
@pytest.mark.asyncio
async def test_the_simulator_starts_after_the_platforms_in_the_background(
    _no_registry_on_mock_hass,
):
    mock_hass = _hass_for_setup()
    mock_entry = _entry({"simulator_enabled": True})
    started = _capture_background(mock_entry)
    enable, retire = _no_registry_on_mock_hass
    order: list[str] = []
    enable.side_effect = lambda *_: order.append("enable")
    retire.side_effect = lambda *_: order.append("retire")
    mock_hass.config_entries.async_forward_entry_setups.side_effect = (
        lambda *_: order.append("forward")
    )

    with (
        patch("custom_components.nwp500.NWP500DataUpdateCoordinator") as cls,
        patch(
            "custom_components.nwp500.simulator_deps.async_ensure",
            AsyncMock(return_value=DepsResult(ok=True)),
        ),
        patch(
            "custom_components.nwp500.simulator.async_setup_simulator",
            new=AsyncMock(),
        ) as setup,
        patch("custom_components.nwp500.ir") as issues,
        patch("custom_components.nwp500.async_dispatcher_send") as send,
    ):
        cls.return_value.async_config_entry_first_refresh = AsyncMock()
        # The heater's schedules are read before the simulator starts.
        cls.return_value.async_wait_initial_reads = AsyncMock(
            side_effect=lambda: setup.assert_not_awaited()
        )
        assert await async_setup_entry(mock_hass, mock_entry) is True

        # Set-up is done, and the heater's platforms are forwarded, before
        # the simulator has started.
        mock_hass.config_entries.async_forward_entry_setups.assert_awaited_once_with(
            mock_entry, _SIMULATOR_PLATFORMS
        )
        setup.assert_not_awaited()
        # Its inputs enabled and retired entities removed before the
        # platforms, so the entities come up as they should.
        enable.assert_called_once_with(mock_hass, mock_entry)
        retire.assert_called_once_with(mock_hass, mock_entry.entry_id)
        assert order == ["enable", "retire", "forward"]
        (start,) = started
        await start

    cls.return_value.async_wait_initial_reads.assert_awaited_once()
    setup.assert_awaited_once_with(mock_hass, mock_entry, cls.return_value)
    issues.async_create_issue.assert_not_called()
    issues.async_delete_issue.assert_any_call(
        mock_hass, DOMAIN, f"simulator_start_failed_{mock_entry.entry_id}"
    )
    send.assert_called_once_with(
        mock_hass, f"nwp500_simulator_started_{mock_entry.entry_id}"
    )


@needs_sim
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("deps", "error", "key", "placeholders"),
    [
        (
            DepsResult(ok=False, reason="missing", missing=("scipy>=1.11.0",)),
            None,
            "simulator_packages_missing",
            {"packages": "scipy"},
        ),
        (
            DepsResult(
                ok=False,
                reason="install_failed",
                missing=("pandas>=2.0.0", "scipy>=1.11.0"),
            ),
            None,
            "simulator_install_failed",
            {"packages": "pandas, scipy"},
        ),
        (
            DepsResult(ok=True),
            RuntimeError("boom"),
            "simulator_start_failed",
            {"reason": "RuntimeError"},
        ),
    ],
)
async def test_a_simulator_that_cannot_start_is_reported_in_repairs(
    deps, error, key, placeholders
):
    mock_hass = _hass_for_setup()
    mock_entry = _entry({"simulator_enabled": True})
    started = _capture_background(mock_entry)

    with (
        patch("custom_components.nwp500.NWP500DataUpdateCoordinator") as cls,
        patch(
            "custom_components.nwp500.simulator_deps.async_ensure",
            AsyncMock(return_value=deps),
        ),
        patch(
            "custom_components.nwp500.simulator.async_setup_simulator",
            new=AsyncMock(side_effect=error),
        ),
        patch("custom_components.nwp500.ir") as issues,
        patch("custom_components.nwp500.async_dispatcher_send") as send,
    ):
        cls.return_value.async_config_entry_first_refresh = AsyncMock()
        cls.return_value.async_wait_initial_reads = AsyncMock()
        assert await async_setup_entry(mock_hass, mock_entry) is True
        (start,) = started
        await start

    issues.async_create_issue.assert_called_once()
    args, kwargs = issues.async_create_issue.call_args
    assert args[1:] == (DOMAIN, f"simulator_start_failed_{mock_entry.entry_id}")
    assert kwargs["translation_key"] == key
    assert kwargs["translation_placeholders"] == placeholders
    send.assert_not_called()


@pytest.mark.asyncio
async def test_unload_stops_a_simulator_still_starting(hass: HomeAssistant):
    from custom_components.nwp500 import (
        async_unload_entry,
    )

    never = asyncio.Event()

    async def starting() -> None:
        await never.wait()

    start = hass.async_create_task(starting())
    await asyncio.sleep(0)
    mock_entry = _entry({"simulator_enabled": True})
    mock_entry.runtime_data = NWP500Data(
        MagicMock(async_shutdown=AsyncMock()),
        platforms=_PLATFORMS,
        simulator_start=start,
    )

    with patch.object(
        hass.config_entries,
        "async_unload_platforms",
        AsyncMock(return_value=True),
    ):
        assert await async_unload_entry(hass, mock_entry) is True

    assert start.cancelled()


def test_every_entity_the_simulator_reads_is_enabled_by_default():
    """A fresh install records each from the start.

    Setup's enabling finds nothing then: the entities are registered as
    the platforms first load, after it.
    """
    from custom_components.nwp500.binary_sensor import (
        BINARY_SENSOR_DESCRIPTIONS,
    )
    from custom_components.nwp500.const import SIMULATOR_HEATER_ENTITIES
    from custom_components.nwp500.sensor import (
        SENSOR_DESCRIPTIONS,
        NWP500LastStatusSensor,
    )

    binary = {
        d.key: d.entity_registry_enabled_default
        for d in BINARY_SENSOR_DESCRIPTIONS
    }
    sensors = {
        d.key: d.entity_registry_enabled_default for d in SENSOR_DESCRIPTIONS
    }
    for domain, key in SIMULATOR_HEATER_ENTITIES:
        if domain == "binary_sensor":
            assert binary[key] is True, key
        elif key == "last_status":
            assert (
                NWP500LastStatusSensor._attr_entity_registry_enabled_default
                is not False
            )
        else:
            assert sensors[key] is True, key


@pytest.mark.asyncio
async def test_it_enables_the_heaters_entities_it_reads(hass: HomeAssistant):
    """Only those the integration disabled; a person's choice stays."""
    entry = MockConfigEntry(domain=DOMAIN, options={"simulator_enabled": True})
    entry.add_to_hass(hass)
    registry = er.async_get(hass)

    def make(domain: str, key: str, by: er.RegistryEntryDisabler | None):
        return registry.async_get_or_create(
            domain,
            DOMAIN,
            f"{MAC}_{key}",
            config_entry=entry,
            disabled_by=by,
        ).entity_id

    integration = er.RegistryEntryDisabler.INTEGRATION
    ambient = make("sensor", "ambient_temperature", integration)
    setpoint = make("sensor", "dhw_temperature_setting", integration)
    target = make(
        "sensor", "hp_lower_off_temp_setting", er.RegistryEntryDisabler.USER
    )
    # Not read by the simulator; and `sub_error_code` ends as `error_code`.
    coil = make("sensor", "evaporator_temperature", integration)
    sub_error = make("sensor", "sub_error_code", integration)

    _async_enable_simulator_inputs(hass, entry)

    assert registry.async_get(ambient).disabled_by is None
    assert registry.async_get(setpoint).disabled_by is None
    assert (
        registry.async_get(target).disabled_by is er.RegistryEntryDisabler.USER
    )
    assert registry.async_get(coil).disabled_by is integration
    assert registry.async_get(sub_error).disabled_by is integration


@pytest.mark.asyncio
async def test_it_enables_nothing_while_new_entities_come_disabled(
    hass: HomeAssistant,
):
    """Review of #271: the entry's "Enable newly added entities" is off.

    Home Assistant registers every new entity disabled by the integration
    then, though it is the person's choice.
    """
    entry = MockConfigEntry(
        domain=DOMAIN,
        options={"simulator_enabled": True},
        pref_disable_new_entities=True,
    )
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    upper = registry.async_get_or_create(
        "sensor", DOMAIN, f"{MAC}_tank_upper_temperature", config_entry=entry
    )
    assert upper.disabled_by is er.RegistryEntryDisabler.INTEGRATION

    _async_enable_simulator_inputs(hass, entry)

    assert (
        registry.async_get(upper.entity_id).disabled_by
        is er.RegistryEntryDisabler.INTEGRATION
    )


@pytest.mark.asyncio
async def test_it_removes_the_entities_it_no_longer_makes(hass: HomeAssistant):
    entry = MockConfigEntry(domain=DOMAIN, options={"simulator_enabled": True})
    entry.add_to_hass(hass)
    registry = er.async_get(hass)

    def make(domain: str, key: str) -> str:
        return registry.async_get_or_create(
            domain, DOMAIN, f"{MAC}_simulator_{key}", config_entry=entry
        ).entity_id

    bath = make("binary_sensor", "bath_ready")
    words = make("sensor", "hot_water_capacity")
    # Kept: the timestamp's key starts as the on/off sensor's did.
    ready_at = make("sensor", "bath_ready_at")
    showers = make("sensor", "showers_ready")

    _async_remove_retired_simulator_entities(hass, entry.entry_id)

    assert registry.async_get(bath) is None
    assert registry.async_get(words) is None
    assert registry.async_get(ready_at) is not None
    assert registry.async_get(showers) is not None


async def _leftovers(
    hass: HomeAssistant,
    hass_storage: dict,
    entry: MockConfigEntry,
    tmp_path: Path,
) -> tuple[er.RegistryEntry, er.RegistryEntry]:
    # The heaters' records, in this test's own directory.
    hass.config.config_dir = str(tmp_path)
    heater = _record_directory(hass, entry) / "aabbccddeeff" / "statuses"
    await hass.async_add_executor_job(
        lambda: heater.mkdir(parents=True, exist_ok=True)
    )
    registry = er.async_get(hass)
    simulated = registry.async_get_or_create(
        "sensor", DOMAIN, f"{MAC}_simulator_heating", config_entry=entry
    )
    other = registry.async_get_or_create(
        "sensor", DOMAIN, f"{MAC}_tank_upper_temperature", config_entry=entry
    )
    ir.async_create_issue(
        hass,
        DOMAIN,
        f"simulator_start_failed_{entry.entry_id}",
        is_fixable=False,
        severity=ir.IssueSeverity.ERROR,
        translation_key="simulator_start_failed",
        translation_placeholders={"reason": "x"},
    )
    key = f"nwp500.simulator_calibration.{entry.entry_id}"
    hass_storage[key] = {"version": 1, "key": key, "data": {"heaters": {}}}
    return simulated, other


@pytest.mark.asyncio
async def test_switching_it_off_removes_what_it_left(
    hass: HomeAssistant, hass_storage, tmp_path
):
    entry = MockConfigEntry(domain=DOMAIN, options={"simulator_enabled": False})
    entry.add_to_hass(hass)
    simulated, other = await _leftovers(hass, hass_storage, entry, tmp_path)

    with patch.object(hass.config_entries, "async_reload", AsyncMock()):
        await async_reload_entry(hass, entry)

    registry = er.async_get(hass)
    assert registry.async_get(simulated.entity_id) is None
    assert registry.async_get(other.entity_id) is not None
    assert not ir.async_get(hass).async_get_issue(
        DOMAIN, f"simulator_start_failed_{entry.entry_id}"
    )
    # Its calibration goes too, and the heaters' records.
    assert f"nwp500.simulator_calibration.{entry.entry_id}" not in hass_storage
    assert not _record_directory(hass, entry).exists()


@pytest.mark.asyncio
async def test_a_reload_with_it_on_keeps_it(
    hass: HomeAssistant, hass_storage, tmp_path
):
    entry = MockConfigEntry(domain=DOMAIN, options={"simulator_enabled": True})
    entry.add_to_hass(hass)
    simulated, _ = await _leftovers(hass, hass_storage, entry, tmp_path)

    with patch.object(hass.config_entries, "async_reload", AsyncMock()):
        await async_reload_entry(hass, entry)

    assert er.async_get(hass).async_get(simulated.entity_id) is not None
    assert f"nwp500.simulator_calibration.{entry.entry_id}" in hass_storage
    assert _record_directory(hass, entry).exists()


@pytest.mark.asyncio
async def test_removing_the_entry_removes_its_repairs_issue(
    hass: HomeAssistant, hass_storage, tmp_path
):
    entry = MockConfigEntry(domain=DOMAIN, options={"simulator_enabled": True})
    entry.add_to_hass(hass)
    await _leftovers(hass, hass_storage, entry, tmp_path)

    await async_remove_entry(hass, entry)

    assert not ir.async_get(hass).async_get_issue(
        DOMAIN, f"simulator_start_failed_{entry.entry_id}"
    )
    assert f"nwp500.simulator_calibration.{entry.entry_id}" not in hass_storage
    assert not _record_directory(hass, entry).exists()


def _record_directory(hass: HomeAssistant, entry: MockConfigEntry) -> Path:
    from custom_components.nwp500.const import simulator_record_directory

    return simulator_record_directory(hass, entry.entry_id)


_ACTIONS = (
    "async_get_scenario",
    "async_simulate",
    "async_time_to_ready",
    "async_next_recovery",
    "async_forecast",
    "async_heater_profile",
)


@pytest.mark.asyncio
@pytest.mark.parametrize("action", _ACTIONS)
async def test_the_service_says_when_the_simulator_is_off(
    hass: HomeAssistant, action
):
    handler = NWP500ServiceHandler(hass)
    coordinator = MagicMock()
    coordinator.entry = MockConfigEntry(domain=DOMAIN, entry_id="e1")
    call = MagicMock()

    with (
        patch.object(
            handler,
            "_get_coordinator_and_mac",
            AsyncMock(return_value=(coordinator, MAC)),
        ),
        patch.dict(sys.modules, dict.fromkeys(_HEAVY)),
        pytest.raises(ServiceValidationError) as err,
    ):
        await getattr(handler, action)(call)

    assert err.value.translation_key == "simulator_not_enabled"


@needs_sim
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("action", "data", "fields"),
    [
        ("async_get_scenario", {}, {}),
        (
            "async_simulate",
            {"hours": 6, "writes": [], "include_points": True},
            {"hours": 6, "writes": [], "plan": None, "include_points": True},
        ),
        (
            "async_simulate",
            {"include_points": False},
            {
                "hours": None,
                "writes": None,
                "plan": None,
                "include_points": False,
            },
        ),
        (
            "async_simulate",
            {"plan": {"protocol": "1"}, "include_points": False},
            {
                "hours": None,
                "writes": None,
                "plan": {"protocol": "1"},
                "include_points": False,
            },
        ),
        (
            "async_time_to_ready",
            {"bath_gal": 30.0},
            {"bath_gal": 30.0, "shower_gal": None},
        ),
        ("async_next_recovery", {}, {}),
        (
            "async_forecast",
            {"target_time": "at", "target_f": 130.0},
            {"target_time": "at", "target_f": 130.0, "target_lower_f": None},
        ),
        ("async_heater_profile", {}, {}),
    ],
)
async def test_each_action_passes_its_fields_to_the_library_call(
    hass: HomeAssistant, action, data, fields
):
    from custom_components.nwp500.simulator import service

    handler = NWP500ServiceHandler(hass)
    coordinator = MagicMock()
    runner = MagicMock()
    feature = MagicMock(runners={MAC: runner})
    document = {"schema_version": 1, "scenario": {}}
    call = MagicMock(
        data={
            "device_id": "abc",
            "scenario": document,
            "use_heater": False,
            **data,
        }
    )
    answer = {"result": {}, "inputs": {"reasons": [], "notes": []}}

    with (
        patch.object(
            handler,
            "_get_coordinator_and_mac",
            AsyncMock(return_value=(coordinator, MAC)),
        ),
        patch(
            "custom_components.nwp500.services.simulator_feature",
            return_value=feature,
        ),
        patch.object(service, action, AsyncMock(return_value=answer)) as fn,
    ):
        assert await getattr(handler, action)(call) == answer

    fn.assert_awaited_once_with(
        hass, runner, scenario=document, use_heater=False, **fields
    )


@needs_sim
@pytest.mark.asyncio
@pytest.mark.parametrize("action", _ACTIONS)
async def test_a_document_alone_needs_no_heater(hass: HomeAssistant, action):
    """Another integration can model any tank without naming a heater."""
    from custom_components.nwp500.simulator import service

    handler = NWP500ServiceHandler(hass)
    entry = MockConfigEntry(domain=DOMAIN, entry_id="e1")
    document = {"schema_version": 1, "scenario": {}}
    # Each action's own required fields, as its schema fills them.
    call = MagicMock(
        data={
            "scenario": document,
            "use_heater": False,
            "include_points": False,
            "target_time": "at",
        }
    )
    answer = {"result": {}, "inputs": {"reasons": [], "notes": []}}
    heater = AsyncMock()

    with (
        patch.object(handler, "_get_coordinator_and_mac", heater),
        patch.object(
            hass.config_entries,
            "async_loaded_entries",
            MagicMock(return_value=[entry]),
        ),
        patch(
            "custom_components.nwp500.services.simulator_feature",
            return_value=MagicMock(runners={}),
        ),
        patch.object(service, action, AsyncMock(return_value=answer)) as fn,
    ):
        assert await getattr(handler, action)(call) == answer

    heater.assert_not_awaited()
    assert fn.await_args.args == (hass, None)
    assert fn.await_args.kwargs["use_heater"] is False

    # Nowhere the simulator runs, it says so.
    with (
        patch.object(
            hass.config_entries,
            "async_loaded_entries",
            MagicMock(return_value=[entry]),
        ),
        patch(
            "custom_components.nwp500.services.simulator_feature",
            return_value=None,
        ),
        pytest.raises(ServiceValidationError) as err,
    ):
        await getattr(handler, action)(call)
    assert err.value.translation_key == "simulator_not_enabled"


def test_the_action_schemas_need_a_heater_unless_the_document_is_alone():
    import voluptuous as vol

    from custom_components.nwp500.services import (
        SERVICE_SCENARIO_SCHEMA,
        SERVICE_SIMULATE_SCHEMA,
    )

    with pytest.raises(vol.Invalid):
        SERVICE_SCENARIO_SCHEMA({})
    with pytest.raises(vol.Invalid):
        SERVICE_SIMULATE_SCHEMA({"use_heater": True})
    data = SERVICE_SIMULATE_SCHEMA({"use_heater": False, "hours": 6})
    assert data["use_heater"] is False
    assert "device_id" not in data and "entity_id" not in data


def test_the_service_schema_fills_its_defaults():
    from custom_components.nwp500.services import (
        SERVICE_SIMULATE_SCHEMA,
    )

    data = SERVICE_SIMULATE_SCHEMA({"entity_id": "water_heater.heater"})

    # The hours are the scenario's unless given.
    assert "hours" not in data
    assert data["use_heater"] is True
    # Omitted, not empty: an empty list clears a document's writes.
    assert "writes" not in data
    assert data["include_points"] is False


@pytest.mark.parametrize(
    "data",
    [
        {"hours": 169},
        {"hours": 0},
        {"writes": [{"at": "2026-10-21T14:00:00"}]},
        {"writes": [{"at": "2026-10-21T14:00:00", "mode": "turbo"}]},
        {"writes": [{"temperature": 120}]},
    ],
)
def test_the_service_schema_refuses_what_cannot_be_simulated(data):
    import voluptuous as vol

    from custom_components.nwp500.services import (
        SERVICE_SIMULATE_SCHEMA,
    )

    with pytest.raises(vol.Invalid):
        SERVICE_SIMULATE_SCHEMA({"entity_id": "water_heater.heater", **data})


def test_the_service_schema_takes_a_write():
    from custom_components.nwp500.services import (
        SERVICE_SIMULATE_SCHEMA,
    )

    data = SERVICE_SIMULATE_SCHEMA(
        {
            "device_id": "abc",
            "writes": [{"at": "2026-10-21T14:00:00", "temperature": "120"}],
        }
    )

    (write,) = data["writes"]
    assert write["temperature"] == 120.0
    assert write["at"].hour == 14


@pytest.mark.parametrize(
    ("schema", "data"),
    [
        ("SERVICE_SCENARIO_SCHEMA", {"scenario": "not a document"}),
        ("SERVICE_SCENARIO_SCHEMA", {"use_heater": "maybe"}),
        ("SERVICE_TIME_TO_READY_SCHEMA", {"bath_gal": 0}),
        ("SERVICE_TIME_TO_READY_SCHEMA", {"shower_gal": -1}),
        ("SERVICE_FORECAST_SCHEMA", {}),
        ("SERVICE_FORECAST_SCHEMA", {"target_time": "soon"}),
    ],
)
def test_the_action_schemas_refuse_what_cannot_be_asked(schema, data):
    import voluptuous as vol

    import custom_components.nwp500.services as integration

    with pytest.raises(vol.Invalid):
        getattr(integration, schema)(
            {"entity_id": "water_heater.heater", **data}
        )


def test_the_action_schemas_take_a_document():
    from custom_components.nwp500.services import (
        SERVICE_FORECAST_SCHEMA,
        SERVICE_SCENARIO_SCHEMA,
    )

    document = {"schema_version": 1, "scenario": {"horizon": "PT6H"}}
    data = SERVICE_SCENARIO_SCHEMA({"device_id": "abc", "scenario": document})
    assert data["scenario"] == document
    assert data["use_heater"] is True

    data = SERVICE_FORECAST_SCHEMA(
        {"device_id": "abc", "target_time": "2026-10-21T14:00:00"}
    )
    assert data["target_time"].hour == 14


@needs_sim
@pytest.mark.asyncio
async def test_switching_it_off_stops_it_once_and_forgets_it(
    hass: HomeAssistant, hass_storage, tmp_path
):
    """The reload's unload must not stop it again after its files are gone.

    A second stop closes the records and calibration, writing them back.
    """
    entry = MockConfigEntry(
        domain=DOMAIN,
        options={"simulator_enabled": False, "simulator": {}},
    )
    entry.add_to_hass(hass)
    await _leftovers(hass, hass_storage, entry, tmp_path)
    feature = MagicMock(async_stop=AsyncMock())
    never = asyncio.Event()
    start = hass.async_create_task(never.wait())
    entry.runtime_data = NWP500Data(
        MagicMock(), simulator=feature, simulator_start=start
    )

    with patch.object(hass.config_entries, "async_reload", AsyncMock()):
        await async_reload_entry(hass, entry)

    feature.async_stop.assert_awaited_once()
    assert entry.runtime_data.simulator is None
    assert entry.runtime_data.simulator_start is None
    assert start.cancelled()


def _device(hass: HomeAssistant, entry: MockConfigEntry, mac: str):
    from homeassistant.helpers import device_registry as dr

    return dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, mac)}
    )


@pytest.mark.asyncio
async def test_a_heater_still_on_the_account_cannot_be_deleted(
    hass: HomeAssistant,
):
    from custom_components.nwp500 import (
        async_remove_config_entry_device,
    )

    entry = MockConfigEntry(domain=DOMAIN, options={})
    entry.add_to_hass(hass)
    entry.runtime_data = NWP500Data(MagicMock(data={MAC: {}}))

    assert not await async_remove_config_entry_device(
        hass, entry, _device(hass, entry, MAC)
    )


@pytest.mark.asyncio
async def test_deleting_a_heater_gone_from_the_account_drops_its_data(
    hass: HomeAssistant, hass_storage, tmp_path
):
    from custom_components.nwp500 import (
        async_remove_config_entry_device,
    )
    from custom_components.nwp500.const import (
        simulator_heater_record_directory,
    )

    hass.config.config_dir = str(tmp_path)
    gone, kept = "11:22:33:44:55:66", MAC
    entry = MockConfigEntry(domain=DOMAIN, options={})
    entry.add_to_hass(hass)
    entry.runtime_data = NWP500Data(MagicMock(data={kept: {}}))
    key = f"nwp500.simulator_calibration.{entry.entry_id}"
    hass_storage[key] = {
        "version": 1,
        "key": key,
        "data": {"heaters": {gone: {"error": None}, kept: {"error": None}}},
    }
    for mac in (gone, kept):
        directory = simulator_heater_record_directory(hass, entry.entry_id, mac)
        directory.mkdir(parents=True)

    assert await async_remove_config_entry_device(
        hass, entry, _device(hass, entry, gone)
    )
    await hass.async_block_till_done()

    assert set(hass_storage[key]["data"]["heaters"]) == {kept}
    assert not simulator_heater_record_directory(
        hass, entry.entry_id, gone
    ).exists()
    assert simulator_heater_record_directory(
        hass, entry.entry_id, kept
    ).exists()


@pytest.mark.asyncio
async def test_deleting_a_heater_without_a_mac_keeps_the_others_records(
    hass: HomeAssistant, tmp_path
):
    from custom_components.nwp500 import (
        async_remove_config_entry_device,
    )
    from custom_components.nwp500.const import (
        simulator_heater_record_directory,
        simulator_record_directory,
    )

    hass.config.config_dir = str(tmp_path)
    entry = MockConfigEntry(domain=DOMAIN, options={})
    entry.add_to_hass(hass)
    entry.runtime_data = NWP500Data(MagicMock(data={MAC: {}}))
    blank = simulator_heater_record_directory(hass, entry.entry_id, "")
    kept = simulator_heater_record_directory(hass, entry.entry_id, MAC)
    blank.mkdir(parents=True)
    kept.mkdir(parents=True)

    assert blank != simulator_record_directory(hass, entry.entry_id)
    assert await async_remove_config_entry_device(
        hass, entry, _device(hass, entry, "")
    )
    await hass.async_block_till_done()

    assert not blank.exists()
    assert kept.exists()
