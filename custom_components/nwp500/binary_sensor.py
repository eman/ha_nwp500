"""Binary sensor platform for Navien NWP500 integration."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    control_feature,
)
from .coordinator import (
    NWP500ConfigEntry,
    NWP500DataUpdateCoordinator,
)
from .entity import (
    NWP500Entity,
    is_recirculation_key,
    sent,
    setup_recirculation_entities,
)

if TYPE_CHECKING:
    from nwp500 import Device  # type: ignore[attr-defined]


@dataclass(frozen=True)
class NWP500BinarySensorEntityDescription(BinarySensorEntityDescription):
    """Describes NWP500 binary sensor entity."""

    value_fn: Callable[[Any], bool | None] | None = None


def create_binary_sensor_descriptions() -> tuple[
    NWP500BinarySensorEntityDescription, ...
]:
    """Create binary sensor descriptions from constants."""
    descriptions = []

    descriptions.append(
        NWP500BinarySensorEntityDescription(
            key="operation_busy",
            translation_key="operation_busy",
            name="Operation busy",
            device_class=BinarySensorDeviceClass.RUNNING,
            entity_registry_enabled_default=True,
            value_fn=lambda status: getattr(status, "operation_busy", None),
        )
    )

    descriptions.append(
        NWP500BinarySensorEntityDescription(
            key="freeze_protection_use",
            translation_key="freeze_protection_use",
            name="Freeze protection active",
            entity_registry_enabled_default=True,
            value_fn=lambda status: getattr(
                status, "freeze_protection_use", None
            ),
        )
    )

    descriptions.append(
        NWP500BinarySensorEntityDescription(
            key="dhw_use",
            translation_key="dhw_use",
            name="DHW in use",
            device_class=BinarySensorDeviceClass.RUNNING,
            entity_registry_enabled_default=True,
            value_fn=lambda status: getattr(status, "dhw_use", None),
        )
    )

    descriptions.append(
        NWP500BinarySensorEntityDescription(
            key="dhw_use_sustained",
            translation_key="dhw_use_sustained",
            name="DHW use sustained",
            device_class=BinarySensorDeviceClass.RUNNING,
            entity_registry_enabled_default=False,
            value_fn=lambda status: getattr(status, "dhw_use_sustained", None),
        )
    )

    descriptions.append(
        NWP500BinarySensorEntityDescription(
            key="comp_use",
            translation_key="comp_use",
            name="Compressor running",
            device_class=BinarySensorDeviceClass.RUNNING,
            entity_registry_enabled_default=True,
            value_fn=lambda status: getattr(status, "comp_use", None),
        )
    )

    descriptions.append(
        NWP500BinarySensorEntityDescription(
            key="eev_use",
            translation_key="eev_use",
            name="EEV active",
            device_class=BinarySensorDeviceClass.RUNNING,
            entity_registry_enabled_default=False,
            value_fn=lambda status: getattr(status, "eev_use", None),
        )
    )

    descriptions.append(
        NWP500BinarySensorEntityDescription(
            key="eva_fan_use",
            translation_key="eva_fan_use",
            name="Evaporator fan running",
            device_class=BinarySensorDeviceClass.RUNNING,
            entity_registry_enabled_default=False,
            value_fn=lambda status: getattr(status, "eva_fan_use", None),
        )
    )

    descriptions.append(
        NWP500BinarySensorEntityDescription(
            key="heat_upper_use",
            translation_key="heat_upper_use",
            name="Upper electric heating element",
            device_class=BinarySensorDeviceClass.HEAT,
            entity_registry_enabled_default=True,
            value_fn=lambda status: getattr(status, "heat_upper_use", None),
        )
    )

    descriptions.append(
        NWP500BinarySensorEntityDescription(
            key="heat_lower_use",
            translation_key="heat_lower_use",
            name="Lower electric heating element",
            device_class=BinarySensorDeviceClass.HEAT,
            entity_registry_enabled_default=True,
            value_fn=lambda status: getattr(status, "heat_lower_use", None),
        )
    )

    descriptions.append(
        NWP500BinarySensorEntityDescription(
            key="scald_use",
            translation_key="scald_use",
            name="Scald protection warning",
            device_class=BinarySensorDeviceClass.SAFETY,
            entity_registry_enabled_default=False,
            value_fn=lambda status: getattr(status, "scald_use", None),
        )
    )

    descriptions.append(
        NWP500BinarySensorEntityDescription(
            key="anti_legionella_use",
            translation_key="anti_legionella_use",
            name="Anti-Legionella enabled",
            entity_registry_enabled_default=False,
            value_fn=lambda status: getattr(
                status, "anti_legionella_use", None
            ),
        )
    )

    descriptions.append(
        NWP500BinarySensorEntityDescription(
            key="anti_legionella_operation_busy",
            translation_key="anti_legionella_operation_busy",
            name="Anti-Legionella cycle running",
            device_class=BinarySensorDeviceClass.RUNNING,
            # The simulator reads its history (SIMULATOR_HEATER_ENTITIES).
            entity_registry_enabled_default=True,
            value_fn=lambda status: getattr(
                status, "anti_legionella_operation_busy", None
            ),
        )
    )

    descriptions.append(
        NWP500BinarySensorEntityDescription(
            key="air_filter_alarm_use",
            translation_key="air_filter_alarm_use",
            name="Air filter alarm enabled",
            entity_registry_enabled_default=False,
            value_fn=lambda status: getattr(
                status, "air_filter_alarm_use", None
            ),
        )
    )

    descriptions.append(
        NWP500BinarySensorEntityDescription(
            key="error_buzzer_use",
            translation_key="error_buzzer_use",
            name="Error buzzer enabled",
            entity_registry_enabled_default=False,
            value_fn=lambda status: getattr(status, "error_buzzer_use", None),
        )
    )

    descriptions.append(
        NWP500BinarySensorEntityDescription(
            key="eco_use",
            translation_key="eco_use",
            name="Overheat protection enabled",
            entity_registry_enabled_default=False,
            value_fn=lambda status: getattr(status, "eco_use", None),
        )
    )

    descriptions.append(
        NWP500BinarySensorEntityDescription(
            key="program_reservation_use",
            translation_key="program_reservation_use",
            name="Program reservation active",
            entity_registry_enabled_default=False,
            value_fn=lambda status: getattr(
                status, "program_reservation_use", None
            ),
        )
    )

    descriptions.append(
        NWP500BinarySensorEntityDescription(
            key="shut_off_valve_use",
            translation_key="shut_off_valve_use",
            name="Shut-off valve status",
            entity_registry_enabled_default=False,
            value_fn=lambda status: getattr(status, "shut_off_valve_use", None),
        )
    )

    descriptions.append(
        NWP500BinarySensorEntityDescription(
            key="con_ovr_sensor_use",
            translation_key="con_ovr_sensor_use",
            name="Condensate overflow sensor active",
            entity_registry_enabled_default=False,
            value_fn=lambda status: getattr(status, "con_ovr_sensor_use", None),
        )
    )

    descriptions.append(
        NWP500BinarySensorEntityDescription(
            key="wtr_ovr_sensor_use",
            translation_key="wtr_ovr_sensor_use",
            name="Water leak detected",
            device_class=BinarySensorDeviceClass.SAFETY,
            entity_registry_enabled_default=False,
            value_fn=lambda status: getattr(status, "wtr_ovr_sensor_use", None),
        )
    )

    descriptions.append(
        NWP500BinarySensorEntityDescription(
            key="did_reload",
            translation_key="did_reload",
            name="Device recently reloaded",
            entity_registry_enabled_default=False,
            value_fn=lambda status: getattr(status, "did_reload", None),
        )
    )

    descriptions.append(
        NWP500BinarySensorEntityDescription(
            key="recirculation_pump_operation_status",
            translation_key="recirculation_pump_operation_status",
            name="Recirculation pump running",
            device_class=BinarySensorDeviceClass.RUNNING,
            entity_registry_enabled_default=False,
            value_fn=lambda status: getattr(
                status, "recirc_pump_operation_status", None
            ),
        )
    )

    descriptions.append(
        NWP500BinarySensorEntityDescription(
            key="recirculation_operation_busy",
            translation_key="recirculation_operation_busy",
            name="Recirculation operation busy",
            device_class=BinarySensorDeviceClass.RUNNING,
            entity_registry_enabled_default=False,
            value_fn=lambda status: getattr(
                status, "recirc_operation_busy", None
            ),
        )
    )

    descriptions.append(
        NWP500BinarySensorEntityDescription(
            key="recirculation_hot_button_ready",
            translation_key="recirculation_hot_button_ready",
            name="Recirculation hot button ready",
            entity_registry_enabled_default=False,
            value_fn=lambda status: getattr(
                status, "recirc_hot_btn_ready", None
            ),
        )
    )

    descriptions.append(
        NWP500BinarySensorEntityDescription(
            key="recirculation_reservation_use",
            translation_key="recirculation_reservation_use",
            name="Recirculation reservation active",
            entity_registry_enabled_default=False,
            value_fn=lambda status: getattr(
                status, "recirc_reservation_use", None
            ),
        )
    )

    descriptions.append(
        NWP500BinarySensorEntityDescription(
            key="tou_override_status",
            translation_key="tou_override_status",
            name="TOU override status",
            entity_registry_enabled_default=True,
            value_fn=lambda status: getattr(
                status, "tou_override_status", None
            ),
        )
    )

    descriptions.append(
        NWP500BinarySensorEntityDescription(
            key="tou_status",
            translation_key="tou_status",
            name="TOU status",
            entity_registry_enabled_default=True,
            value_fn=lambda status: getattr(status, "tou_status", None),
        )
    )

    return tuple(descriptions)


BINARY_SENSOR_DESCRIPTIONS = create_binary_sensor_descriptions()


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: NWP500ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up binary sensor entities from a config entry."""
    coordinator = config_entry.runtime_data.coordinator

    entities: list[BinarySensorEntity] = []
    for mac_address, device_data in coordinator.data.items():
        device = device_data["device"]
        # Recirculation binary sensors are added below, only where the
        # heater has the module.
        for description in BINARY_SENSOR_DESCRIPTIONS:
            if is_recirculation_key(description.key):
                continue
            entities.append(
                NWP500BinarySensor(
                    coordinator, mac_address, device, description
                )
            )

    def recirculation_binary_sensors(
        mac_address: str, device: Device
    ) -> list[BinarySensorEntity]:
        """The binary sensors of a heater with a recirculation module."""
        return [
            NWP500BinarySensor(coordinator, mac_address, device, description)
            for description in BINARY_SENSOR_DESCRIPTIONS
            if is_recirculation_key(description.key)
        ]

    entities.extend(
        setup_recirculation_entities(
            hass,
            config_entry,
            "binary_sensor",
            recirculation_binary_sensors,
            async_add_entities,
        )
    )

    # The external control feature's binary sensors, when it is on. The
    # import is inside the branch: nothing of the feature loads while it
    # is off.
    if (feature := control_feature(config_entry)) is not None:
        from .control.binary_sensor import create_control_binary_sensors

        entities.extend(create_control_binary_sensors(feature))

    async_add_entities(entities, True)


class NWP500BinarySensor(NWP500Entity, BinarySensorEntity):  # type: ignore[reportIncompatibleVariableOverride,unused-ignore]
    """Navien NWP500 binary sensor entity."""

    entity_description: NWP500BinarySensorEntityDescription  # pyright: ignore[reportIncompatibleVariableOverride]

    def __init__(
        self,
        coordinator: NWP500DataUpdateCoordinator,
        mac_address: str,
        device: Device,
        description: NWP500BinarySensorEntityDescription,
    ) -> None:
        """Initialize the binary sensor."""
        super().__init__(coordinator, mac_address, device)
        self.entity_description = description  # pyright: ignore[reportIncompatibleVariableOverride]
        self._attr_unique_id = f"{mac_address}_{description.key}"

    @property
    def is_on(self) -> bool | None:  # type: ignore[reportIncompatibleVariableOverride,unused-ignore]
        """Return true if the binary sensor is on."""
        if not (status := self._status):
            return None
        if self.entity_description.value_fn:
            try:
                return sent(self.entity_description.value_fn(status))
            except AttributeError, TypeError:
                return None
        return None
