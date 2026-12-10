"""What the integration keeps, by name: options, storage, records, issues.

The names removing a config entry or a device needs, apart from const
because const imports nwp500-python: with a stale awscrt
(restart_required) the integration imports nothing that does, and an entry
removed then must still take its stored state with it. const re-exports
everything here.
"""

from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from homeassistant.helpers.storage import STORAGE_DIR

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


DOMAIN: Final = "nwp500"

# External control's option; an entry has it once the feature was ever
# switched on.
CONF_CONTROL_ENABLED: Final = "control_enabled"

# The Repairs issue raised while external control is on but failed to start.
ISSUE_CONTROL_START_FAILED: Final = "control_start_failed"
# The Repairs issue raised while external control's plan entity is missing.
ISSUE_CONTROL_PLAN_ENTITY_MISSING: Final = "control_plan_entity_missing"

# What external control leaves behind, known here so the off path can remove
# it without importing the feature: its entities' unique ids carry this
# marker after the MAC, and its state is kept under this storage key.
CONTROL_UNIQUE_ID_MARKER: Final = "_control_"


def control_storage_key(entry_id: str) -> str:
    """The storage key of an entry's external control state."""
    return f"{DOMAIN}.control.{entry_id}"


# The simulator's option; an entry has it once the simulator was ever
# switched on.
CONF_SIMULATOR_ENABLED: Final = "simulator_enabled"

# The Repairs issue raised while the simulator is on but failed to start.
# One issue, worded by why: its packages are missing and Home Assistant
# installs none, their install failed (retried only after a restart), or
# anything else (retried on a reload).
ISSUE_SIMULATOR_START_FAILED: Final = "simulator_start_failed"

# What the simulator leaves behind, known here so the off path can remove
# it without importing the simulator.
SIMULATOR_UNIQUE_ID_MARKER: Final = "_simulator_"

# The simulator's calibration, per config entry: `<key>.<entry_id>`.
SIMULATOR_CALIBRATION_STORAGE_KEY: Final = f"{DOMAIN}.simulator_calibration"
SIMULATOR_CALIBRATION_STORAGE_VERSION: Final = 1
#: The heaters' own records of their statuses, for the calibration: a
#: directory per config entry under `.storage/nwp500/`.
SIMULATOR_RECORD_DIRECTORY: Final = "simulator_record"


def simulator_record_directory(hass: HomeAssistant, entry_id: str) -> Path:
    """Where a config entry's heaters' records are kept."""
    return Path(
        hass.config.path(
            STORAGE_DIR, DOMAIN, SIMULATOR_RECORD_DIRECTORY, entry_id
        )
    )


def simulator_heater_record_directory(
    hass: HomeAssistant, entry_id: str, mac_address: str
) -> Path:
    """Where one heater's record is kept.

    Never the entry's own directory: removing a heater with no letters or
    digits in its MAC address would remove every heater's record.
    """
    slug = "".join(ch for ch in mac_address.lower() if ch.isalnum())
    return simulator_record_directory(hass, entry_id) / (slug or "_")


def simulator_feature(entry: Any) -> Any | None:
    """Return the running simulator for an entry, or None.

    None too for an entry not loaded; typed loosely, as `control_feature`.
    """
    return getattr(getattr(entry, "runtime_data", None), "simulator", None)
