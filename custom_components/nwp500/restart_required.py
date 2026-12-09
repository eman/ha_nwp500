"""The restart that finishes an update of the AWS SDK.

nwp500-python runs on the AWS SDK, awscrt. Home Assistant installs this
integration's requirements as it sets it up, after the integrations it
sets up first, and Home Assistant Cloud, one of those, imports awscrt
itself (botocore does, for `awscrt.auth`). When an update of this
integration's requirements changes awscrt's version, the process keeps
the awscrt Cloud imported before the install, while the modules this
integration imports next come from the version installed since. Mixed,
they fail: awscrt 0.38.3's `awscrt.mqtt5` imports
`ExponentialBackoffJitterMode` from `awscrt.io`, which 0.36.1's does not
define. Python cannot replace the awscrt a process holds, its compiled
part least of all; only a restart loads the installed one.

So the integration checks for this before it imports nwp500-python, and
when it finds it sets up nothing but a repair that restarts Home Assistant.

This module imports nothing of nwp500-python's, nor any module of this
integration that does: const imports nwp500-python.
"""

import importlib.metadata
import logging
import sys
from dataclasses import dataclass
from typing import Final

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir

_LOGGER = logging.getLogger(__name__)

#: const.DOMAIN, which this module cannot import.
DOMAIN: Final = "nwp500"

#: The repair, and the set-up error, of a stale awscrt.
ISSUE_RESTART_REQUIRED: Final = "restart_required"

_SDK: Final = "awscrt"


@dataclass(frozen=True)
class StaleSdk:
    """The awscrt this process imported, and the one installed since."""

    loaded: str
    installed: str


def stale_sdk() -> StaleSdk | None:
    """The awscrt this process holds, when another version is installed.

    None when awscrt is not imported yet (nwp500-python then imports the
    installed one), when the two versions agree, or when either is unknown.
    Reads the installed version from the package's metadata on disk, so it
    runs where Home Assistant imports the integration: in an executor.
    """
    module = sys.modules.get(_SDK)
    if module is None:
        return None
    loaded = getattr(module, "__version__", None)
    try:
        installed = importlib.metadata.version(_SDK)
    except importlib.metadata.PackageNotFoundError:
        return None
    if not isinstance(loaded, str) or loaded == installed:
        return None
    return StaleSdk(loaded=loaded, installed=installed)


@callback
def async_report(hass: HomeAssistant, stale: StaleSdk) -> None:
    """Log the stale awscrt and raise the repair that restarts."""
    _LOGGER.error(
        "Home Assistant installed awscrt %s for nwp500-python while it was "
        "starting, after another integration had imported awscrt %s. The "
        "NWP500 integration is not set up: restart Home Assistant to load "
        "awscrt %s",
        stale.installed,
        stale.loaded,
        stale.installed,
    )
    ir.async_create_issue(
        hass,
        DOMAIN,
        ISSUE_RESTART_REQUIRED,
        is_fixable=True,
        is_persistent=False,
        severity=ir.IssueSeverity.ERROR,
        translation_key=ISSUE_RESTART_REQUIRED,
        translation_placeholders={
            "loaded": stale.loaded,
            "installed": stale.installed,
        },
    )
