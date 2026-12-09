"""Tests for the restart that finishes an update of awscrt."""

from __future__ import annotations

import importlib.metadata
import subprocess
import sys
import textwrap
import types
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ConfigEntryError, HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant.common import async_mock_service

import custom_components.nwp500 as integration
from custom_components.nwp500 import const, restart_required
from custom_components.nwp500.repairs import (
    RestartRequiredFlow,
    async_create_fix_flow,
)
from custom_components.nwp500.restart_required import (
    DOMAIN,
    ISSUE_RESTART_REQUIRED,
    StaleSdk,
    stale_sdk,
)

STALE = StaleSdk(loaded="0.36.1", installed="0.38.3")


def _loaded(monkeypatch: pytest.MonkeyPatch, version: object) -> None:
    """Make the process hold an awscrt of `version` (None: no __version__)."""
    module = types.ModuleType("awscrt")
    if version is not None:
        module.__version__ = version  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "awscrt", module)


def _installed(monkeypatch: pytest.MonkeyPatch, version: str | None) -> None:
    """Make the installed awscrt `version` (None: not installed)."""

    def fake(name: str) -> str:
        assert name == "awscrt"
        if version is None:
            raise importlib.metadata.PackageNotFoundError(name)
        return version

    monkeypatch.setattr(restart_required.importlib.metadata, "version", fake)


def test_domain_is_the_integrations():
    assert DOMAIN == const.DOMAIN


def test_not_stale_before_awscrt_is_imported(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delitem(sys.modules, "awscrt", raising=False)
    _installed(monkeypatch, "0.38.3")
    assert stale_sdk() is None


def test_not_stale_when_the_versions_agree(monkeypatch: pytest.MonkeyPatch):
    _loaded(monkeypatch, "0.38.3")
    _installed(monkeypatch, "0.38.3")
    assert stale_sdk() is None


def test_stale_when_another_version_is_installed(
    monkeypatch: pytest.MonkeyPatch,
):
    _loaded(monkeypatch, "0.36.1")
    _installed(monkeypatch, "0.38.3")
    assert stale_sdk() == STALE


@pytest.mark.parametrize(
    ("loaded", "installed"),
    [(None, "0.38.3"), ("0.36.1", None)],
    ids=["loaded-unknown", "installed-unknown"],
)
def test_not_stale_when_a_version_is_unknown(
    monkeypatch: pytest.MonkeyPatch, loaded: str | None, installed: str | None
):
    _loaded(monkeypatch, loaded)
    _installed(monkeypatch, installed)
    assert stale_sdk() is None


def test_this_process_is_not_stale():
    """The test environment's own awscrt is the installed one."""
    assert stale_sdk() is None


def test_a_stale_awscrt_imports_nothing_of_nwp500_python():
    """With a stale awscrt the package imports without nwp500-python.

    Runs in a fresh interpreter, where an awscrt of another version than
    the installed one is already imported, and nwp500-python cannot be.
    What still runs in full there (removing the entry or a device, and
    migrating the entry) must find every global it reads.
    """
    script = textwrap.dedent(
        """
        import builtins, dis, sys, types
        stale = types.ModuleType("awscrt")
        stale.__version__ = "0.0.1"
        sys.modules["awscrt"] = stale

        class Refuse:
            def find_spec(self, name, path=None, target=None):
                if name == "nwp500" or name.startswith("nwp500."):
                    raise ImportError(f"{name} imported")
                return None

        sys.meta_path.insert(0, Refuse())
        import custom_components.nwp500 as integration
        import custom_components.nwp500.repairs
        assert integration._STALE_SDK is not None
        assert integration.DOMAIN == "nwp500"

        def globals_read(function):
            code = [function.__code__]
            names = set()
            while code:
                current = code.pop()
                for instruction in dis.get_instructions(current):
                    if instruction.opname == "LOAD_GLOBAL":
                        names.add(instruction.argval)
                code += [c for c in current.co_consts if hasattr(c, "co_code")]
            return names

        runs_in_full = [
            integration.async_remove_entry,
            integration.async_remove_config_entry_device,
            integration.async_migrate_entry,
        ]
        seen = set()
        while runs_in_full:
            function = runs_in_full.pop()
            if function in seen:
                continue
            seen.add(function)
            for name in globals_read(function):
                value = vars(integration).get(name, getattr(builtins, name, None))
                assert value is not None, f"{function.__name__} reads {name}"
                if getattr(value, "__module__", None) == integration.__name__:
                    runs_in_full.append(value)
        print("ok")
        """
    )
    result = subprocess.run(  # noqa: S603 - this interpreter, our script
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
        cwd=Path(__file__).parents[2],
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"


async def test_report_raises_the_repair(hass: HomeAssistant):
    restart_required.async_report(hass, STALE)

    issue = ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_RESTART_REQUIRED)
    assert issue is not None
    assert issue.is_fixable
    assert not issue.is_persistent
    assert issue.severity is ir.IssueSeverity.ERROR
    assert issue.translation_placeholders == {
        "loaded": "0.36.1",
        "installed": "0.38.3",
    }


async def test_setup_with_a_stale_awscrt_only_reports(hass: HomeAssistant):
    with (
        patch.object(integration, "_STALE_SDK", STALE),
        patch.object(integration, "async_setup_services") as services,
    ):
        assert await integration.async_setup(hass, {})

    services.assert_not_called()
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_RESTART_REQUIRED)


async def test_setup_entry_with_a_stale_awscrt_fails(hass: HomeAssistant):
    with (
        patch.object(integration, "_STALE_SDK", STALE),
        patch.object(integration, "NWP500DataUpdateCoordinator") as coordinator,
        pytest.raises(ConfigEntryError) as raised,
    ):
        await integration.async_setup_entry(hass, MagicMock())

    coordinator.assert_not_called()
    assert raised.value.translation_key == ISSUE_RESTART_REQUIRED
    assert raised.value.translation_placeholders == {
        "loaded": "0.36.1",
        "installed": "0.38.3",
    }


async def test_the_fix_restarts_home_assistant(hass: HomeAssistant):
    restarts = async_mock_service(hass, "homeassistant", "restart")
    restart_required.async_report(hass, STALE)
    flow = await async_create_fix_flow(hass, ISSUE_RESTART_REQUIRED, None)
    assert isinstance(flow, RestartRequiredFlow)
    flow.hass = hass
    flow.handler = DOMAIN
    flow.context = {"issue_id": ISSUE_RESTART_REQUIRED}

    form = await flow.async_step_init()
    assert form["type"] == "form"
    assert form["description_placeholders"] == {
        "loaded": "0.36.1",
        "installed": "0.38.3",
    }
    assert not restarts

    done = await flow.async_step_confirm({})
    assert done["type"] == "create_entry"
    assert len(restarts) == 1


async def test_a_refused_restart_keeps_the_issue(hass: HomeAssistant):
    async def refuse(call: ServiceCall) -> None:
        raise HomeAssistantError("the configuration is not valid")

    hass.services.async_register("homeassistant", "restart", refuse)
    restart_required.async_report(hass, STALE)
    flow = await async_create_fix_flow(hass, ISSUE_RESTART_REQUIRED, None)
    flow.hass = hass
    flow.handler = DOMAIN
    flow.context = {"issue_id": ISSUE_RESTART_REQUIRED}

    done = await flow.async_step_confirm({})

    assert done["type"] == "abort"
    assert done["reason"] == "restart_failed"
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_RESTART_REQUIRED)


async def test_no_fix_for_other_issues(hass: HomeAssistant):
    with pytest.raises(ValueError):
        await async_create_fix_flow(hass, "control_start_failed", None)
