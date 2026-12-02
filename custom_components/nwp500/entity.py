"""Base entity class for Navien NWP500 integration."""

import logging
import time
from collections.abc import Callable
from datetime import timedelta
from typing import TYPE_CHECKING, Any, Final, override

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from pydantic import MISSING

from .const import DEFAULT_SCAN_INTERVAL, DOMAIN, STALE_DATA_THRESHOLD
from .coordinator import NWP500ConfigEntry, NWP500DataUpdateCoordinator

if TYPE_CHECKING:
    from homeassistant.helpers.typing import Undefined

    from nwp500 import Device  # type: ignore[attr-defined]
else:
    # Home Assistant 2026.12 renamed the UNDEFINED sentinel Undefined and
    # deprecated the old name; earlier versions have only UNDEFINED.
    try:
        from homeassistant.helpers.typing import Undefined
    except ImportError:
        from homeassistant.helpers.typing import (  # noqa: N811
            UNDEFINED as Undefined,
        )

_LOGGER = logging.getLogger(__name__)


# The water heater's device attributes (`_device_attributes`). They
# describe the device, so the recorder keeps none of them.
DEVICE_ATTRIBUTES: Final = frozenset(
    {
        "home_seq",
        "device_type",
        "connected",
        "model_type_code",
        "controller_sw_version",
        "controller_sw_code",
        "panel_sw_version",
        "panel_sw_code",
        "wifi_sw_version",
        "wifi_sw_code",
        "recirc_sw_version",
        "hpwh_use",
        "recirculation_use",
        "dr_setting_use",
        "anti_legionella_setting_use",
        "freeze_protection_use",
        "smart_diagnostic_use",
        "dhw_temperature_min",
        "dhw_temperature_max",
        "temperature_type",
        "dhw_temperature_setting_use",
        "install_type",
        "country_code",
        "volume_code",
    }
)


def sent[T](value: T) -> T | None:
    """A model field's value, or None where the device did not send it.

    nwp500-python leaves an unsent recirculation field as pydantic's
    MISSING sentinel, which is truthy and no state; to Home Assistant it
    is unknown, like None.
    """
    return None if value is MISSING else value


# Every recirculation entity's key starts with this, so a heater without
# the module can have its leftover registry entries found and removed.
RECIRCULATION_KEY_PREFIX: Final = "recirculation_"


def is_recirculation_key(key: str) -> bool:
    """Whether an entity description's key is a recirculation entity's."""
    return key.startswith(RECIRCULATION_KEY_PREFIX)


def setup_recirculation_entities[E: Entity](
    hass: HomeAssistant,
    config_entry: NWP500ConfigEntry,
    platform: str,
    build: Callable[[str, Device], list[E]],
    async_add_entities: AddEntitiesCallback,
) -> list[E]:
    """A platform's recirculation entities, only on heaters with the module.

    Returns the entities of the heaters already known to have the module,
    for the platform's first batch. A heater whose features arrive after
    setup gets its entities then, through a coordinator listener. A heater
    that reports no module gets none, and the platform's registry entries
    left for it by an earlier version are removed, so they do not linger
    as "no longer provided". Each heater is decided once per setup.
    """
    coordinator = config_entry.runtime_data.coordinator
    decided: set[str] = set()

    def sweep() -> list[E]:
        ready: list[E] = []
        for mac_address, device_data in coordinator.data.items():
            if mac_address in decided:
                continue
            supported = coordinator.supports_recirculation(mac_address)
            if supported is None:
                continue
            decided.add(mac_address)
            if supported:
                ready.extend(build(mac_address, device_data["device"]))
            else:
                _remove_recirculation_entries(
                    hass, config_entry, platform, mac_address
                )
        return ready

    @callback
    def add_late() -> None:
        if late := sweep():
            async_add_entities(late, True)

    config_entry.async_on_unload(coordinator.async_add_listener(add_late))
    return sweep()


def _remove_recirculation_entries(
    hass: HomeAssistant,
    config_entry: NWP500ConfigEntry,
    platform: str,
    mac_address: str,
) -> None:
    """Remove a heater's recirculation entities of one platform."""
    prefixes = (
        f"{mac_address}_{RECIRCULATION_KEY_PREFIX}",
        f"{mac_address}_diagnostic_{RECIRCULATION_KEY_PREFIX}",
    )
    registry = er.async_get(hass)
    for entry in er.async_entries_for_config_entry(
        registry, config_entry.entry_id
    ):
        if entry.domain == platform and entry.unique_id.startswith(prefixes):
            _LOGGER.info(
                "Removing %s: %s reports no recirculation module",
                entry.entity_id,
                mac_address,
            )
            registry.async_remove(entry.entity_id)


class NWP500Entity(CoordinatorEntity[NWP500DataUpdateCoordinator]):
    """Base class for NWP500 entities."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: NWP500DataUpdateCoordinator,
        mac_address: str,
        device: Device,
    ) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self.mac_address = mac_address
        self.device = device
        self._last_feature_update = None
        # Staleness is measured from here until the device's first status.
        self._created_at: float = time.time()

        # Build device info with available information
        self._attr_device_info = self._build_device_info()

        # Set initial attribute states
        self._update_attrs()

    def _update_attrs(self) -> None:
        """Update dynamic attributes based on current data."""
        # Update extra state attributes
        self._attr_extra_state_attributes = self._build_extra_state_attributes()

        # Update device info if features changed
        self._update_device_info()

    def _update_device_info(self) -> None:
        """Update device info if feature data has changed."""
        current_feature = self.coordinator.device_features.get(self.mac_address)

        feature_changed = (
            current_feature != self._last_feature_update
            or self._attr_device_info is None
        )

        if feature_changed:
            self._attr_device_info = self._build_device_info()
            self._last_feature_update = current_feature
            self._update_registry_device()

    def _update_registry_device(self) -> None:
        """Write the new device info to the registry.

        Home Assistant reads `device_info` only when the entity is added;
        the heater's features (firmware, serial, tank) usually arrive
        later. Unchanged fields make the update a no-op, so every entity
        of the heater may call it.
        """
        if (device := self.device_entry) is None:
            return
        info = self._attr_device_info
        if info is None:
            return
        dr.async_get(self.hass).async_update_device(
            device.id,
            sw_version=info.get("sw_version") or Undefined,
            hw_version=info.get("hw_version") or Undefined,
            serial_number=info.get("serial_number") or Undefined,
            model=info.get("model") or Undefined,
            model_id=info.get("model_id") or Undefined,
        )

    @override
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self._update_attrs()
        super()._handle_coordinator_update()

    @property
    @override
    def available(self) -> bool:
        """Return True if entity is available.

        Unavailable once the device has sent no status for
        `STALE_DATA_THRESHOLD` update intervals, which means the MQTT
        connection or the device is likely down. Measured in time, not in
        coordinator updates: updates also come from schedules, replies and
        other heaters on the account.
        """
        if not super().available:
            return False
        device_data = self.device_data
        last_update = device_data.get("last_update") if device_data else None
        since = last_update if last_update is not None else self._created_at
        interval = self.coordinator.update_interval
        seconds = (
            interval.total_seconds()
            if isinstance(interval, timedelta)
            else DEFAULT_SCAN_INTERVAL
        )
        return time.time() - since < STALE_DATA_THRESHOLD * seconds

    @property
    def _status(self) -> Any | None:
        """Get device status with minimal overhead.

        This property provides a cached, efficient way to access device status
        without repeating null checks throughout entity code.

        Returns:
            Device status object or None if unavailable
        """
        if not self.device_data:
            return None
        return self.device_data.get("status")

    def _feature_float(self, name: str) -> float | None:
        """Return a numeric field from the device's feature data.

        Feature data arrives some time after setup, so this is None until
        then, and callers fall back to their own defaults.
        """
        features = self.coordinator.device_features.get(self.mac_address)
        if features is None:
            return None
        try:
            value = getattr(features, name, None)
            return float(value) if value is not None else None
        except TypeError, ValueError:
            return None

    async def _async_dispatch_command(
        self, command: str, **kwargs: Any
    ) -> None:
        """Send a control command, raising if it did not go through.

        The coordinator reports a failure as False after logging it, which
        covers a failed publish, a value the library rejects, and a command
        the device does not support. Returning quietly would let the service
        call succeed while nothing changed, so automations and scripts could
        not tell the command failed.

        Raises:
            HomeAssistantError: The command was not sent to the device.
        """
        if not await self.coordinator.async_control_device(
            self.mac_address, command, **kwargs
        ):
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="command_failed",
                translation_placeholders={"command": command},
            )

    async def _async_send_command(self, command: str, **kwargs: Any) -> None:
        """Send a control command, then refresh so entities show the result.

        Raises:
            HomeAssistantError: The command was not sent to the device.
        """
        await self._async_dispatch_command(command, **kwargs)
        await self.coordinator.async_request_refresh()

    def _get_status_attrs(self, *attrs: str) -> dict[str, Any]:
        """Efficiently get multiple status attributes at once.

        This method leverages Python 3.13's optimized dictionary operations
        to reduce overhead from repetitive getattr() calls.

        Args:
            *attrs: Variable number of attribute names to fetch

        Returns:
            Dictionary mapping attribute names to their values (or None)
        """
        if not (status := self._status):
            return dict.fromkeys(attrs)
        return {attr: getattr(status, attr, None) for attr in attrs}

    def _build_device_info(self) -> DeviceInfo:
        """Build device info with all available information."""
        # Use device name from library
        device_name = self.device.device_info.device_name or "Navien NWP500"

        # Get device feature info for detailed information
        serial_number = None
        sw_version = None
        hw_version = None
        model_name = "NWP500"
        model_id = None
        configuration_url = None
        suggested_area = "Utility Room"

        device_feature = self.coordinator.device_features.get(self.mac_address)

        _LOGGER.debug(
            "Building device info for %s - feature_available=%s",
            self.mac_address,
            device_feature is not None,
        )

        if device_feature:
            # Serial number from controller
            serial_number = getattr(
                device_feature, "controller_serial_number", None
            )

            # Firmware versions
            controller_fw = getattr(
                device_feature, "controller_sw_version", None
            )
            wifi_fw = getattr(device_feature, "wifi_sw_version", None)

            _LOGGER.debug(
                "Device feature data: controller_fw=%s wifi_fw=%s serial=%s",
                controller_fw,
                wifi_fw,
                serial_number,
            )

            # Build software version: "Controller.WiFi" format
            if controller_fw and wifi_fw:
                sw_version = f"{controller_fw}.{wifi_fw}"
            elif controller_fw:
                sw_version = controller_fw

            # Get volume code
            volume_code = getattr(device_feature, "volume_code", None)

            # Hardware version: tank volume from library
            hw_version = None
            if volume_code is not None:
                # Try to get human readable text from library if available
                try:
                    from nwp500.enums import VOLUME_CODE_TEXT

                    if volume_code in VOLUME_CODE_TEXT:
                        hw_version = VOLUME_CODE_TEXT[volume_code]
                except ImportError, AttributeError, TypeError:
                    pass

                if hw_version is None:
                    if hasattr(volume_code, "name"):
                        hw_version = volume_code.name
                    else:
                        hw_version = str(volume_code)

            _LOGGER.debug("Device capacity: volume_code=%s", volume_code)

            # Model identifier: the device family code the device reports.
            # `model` stays the human-readable name; Home Assistant shows
            # `model_id` beside it, which is where a code belongs. Typed
            # `UnitType | int` by the library, so an unknown code arrives as
            # a plain int and is shown as its number.
            model_type_code = getattr(device_feature, "model_type_code", None)
            if model_type_code is not None:
                model_id = str(
                    getattr(model_type_code, "name", model_type_code)
                )

            _LOGGER.debug(
                "Final device info: model=%s model_id=%s sw_version=%s "
                "hw_version=%s serial=%s",
                model_name,
                model_id,
                sw_version,
                hw_version,
                serial_number,
            )

        # Configuration URL for Navien Smart Control app
        configuration_url = (
            f"https://app.naviensmartcontrol.com/device/{self.mac_address}"
        )

        # Create DeviceInfo
        return DeviceInfo(
            identifiers={(DOMAIN, self.mac_address)},
            name=device_name,
            manufacturer="Navien",
            model=model_name,
            model_id=model_id,
            serial_number=serial_number,
            hw_version=hw_version,
            sw_version=sw_version,
            configuration_url=configuration_url,
            suggested_area=suggested_area,
        )

    @property
    def device_data(self) -> dict[str, Any] | None:
        """Return the device data."""
        if not self.coordinator.data:
            return None
        return self.coordinator.data.get(self.mac_address)

    @property
    def device_name(self) -> str:
        """Return the device name."""
        return self.device.device_info.device_name or "NWP500"

    def _build_extra_state_attributes(self) -> dict[str, Any]:
        """The entity's own attributes: none, unless a platform adds some."""
        return {}

    def _device_attributes(self) -> dict[str, Any]:
        """The heater's account and feature data, for the water heater entity.

        They describe the device, not an entity's state, and change rarely:
        the water heater carries them, unrecorded (`DEVICE_ATTRIBUTES`), and
        diagnostics hold the full feature data.
        """
        attrs: dict[str, Any] = {}

        if self.device_data:
            # Read the device the coordinator holds now, not the one captured
            # at platform setup: the periodic REST refresh rebinds it, and
            # `connected` and `model_type_code` would otherwise stay frozen
            # at their setup-time values for the life of the config entry.
            device = self.device_data.get("device", self.device)
            device_info = device.device_info
            attrs.update(
                {
                    "home_seq": device_info.home_seq,
                    "device_type": device_info.device_type,
                    "connected": device_info.connected,
                    # Cloud-side model identifier, added to the model in
                    # nwp500-python 9.3.1. None on accounts where the cloud
                    # does not populate it.
                    "model_type_code": getattr(
                        device_info, "model_type_code", None
                    ),
                }
            )

            # Location (address/city/state/coordinates) is deliberately not
            # exposed here. It is account metadata, not entity state: it never
            # changes, so it would be duplicated across every entity and
            # written to the recorder on each state change. See
            # async_get_config_entry_diagnostics for the location payload.

            # Add device feature info if available (technical details
            # not in device info)
            device_feature = self.coordinator.device_features.get(
                self.mac_address
            )
            if device_feature:
                # Individual firmware versions for technical analysis
                controller_version = getattr(
                    device_feature, "controller_sw_version", None
                )
                controller_code = getattr(
                    device_feature, "controller_sw_code", None
                )
                panel_version = getattr(
                    device_feature, "panel_sw_version", None
                )
                panel_code = getattr(device_feature, "panel_sw_code", None)
                wifi_version = getattr(device_feature, "wifi_sw_version", None)
                wifi_code = getattr(device_feature, "wifi_sw_code", None)
                recirc_version = sent(
                    getattr(device_feature, "recirc_sw_version", None)
                )

                attrs.update(
                    {
                        "controller_sw_version": controller_version,
                        "controller_sw_code": controller_code,
                        "panel_sw_version": panel_version,
                        "panel_sw_code": panel_code,
                        "wifi_sw_version": wifi_version,
                        "wifi_sw_code": wifi_code,
                    }
                )

                if recirc_version:
                    attrs["recirc_sw_version"] = recirc_version

                # Capabilities
                attrs.update(
                    {
                        "hpwh_use": getattr(device_feature, "hpwh_use", None),
                        "recirculation_use": getattr(
                            device_feature, "recirculation_use", None
                        ),
                        "dr_setting_use": getattr(
                            device_feature, "dr_setting_use", None
                        ),
                        "anti_legionella_setting_use": getattr(
                            device_feature, "anti_legionella_setting_use", None
                        ),
                        "freeze_protection_use": getattr(
                            device_feature, "freeze_protection_use", None
                        ),
                        "smart_diagnostic_use": getattr(
                            device_feature, "smart_diagnostic_use", None
                        ),
                    }
                )

                # Operating limits
                attrs.update(
                    {
                        "dhw_temperature_min": getattr(
                            device_feature, "dhw_temperature_min", None
                        ),
                        "dhw_temperature_max": getattr(
                            device_feature, "dhw_temperature_max", None
                        ),
                        "temperature_type": getattr(
                            device_feature, "temperature_type", None
                        ),
                        "dhw_temperature_setting_use": getattr(
                            device_feature, "dhw_temperature_setting_use", None
                        ),
                    }
                )

                # Installation info
                volume_code_value = getattr(device_feature, "volume_code", None)
                attrs.update(
                    {
                        "install_type": getattr(
                            device_feature, "install_type", None
                        ),
                        "country_code": getattr(
                            device_feature, "country_code", None
                        ),
                    }
                )

                # Add volume_code text from library
                if volume_code_value is not None:
                    attrs["volume_code"] = str(volume_code_value)

        return attrs
