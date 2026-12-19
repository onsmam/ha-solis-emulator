"""Binary sensors of the Solis Modbus Emulator."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import override

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import SolisEmulatorConfigEntry
from .emulator import TOPIC_CONNECTION, TOPIC_DISPATCH, SolisEmulator
from .entity import EmulatorEntity, EmulatorEntityDescription

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class EmulatorBinarySensorDescription(
    EmulatorEntityDescription, BinarySensorEntityDescription
):
    """Describe an emulator binary sensor."""

    is_on_fn: Callable[[SolisEmulator], bool]


BINARY_SENSORS: tuple[EmulatorBinarySensorDescription, ...] = (
    EmulatorBinarySensorDescription(
        key="dispatch_actief",
        topics=(TOPIC_DISPATCH,),
        device_class=BinarySensorDeviceClass.RUNNING,
        is_on_fn=lambda e: e.is_active(),
    ),
    EmulatorBinarySensorDescription(
        key="netladen_toegestaan",
        topics=(TOPIC_DISPATCH,),
        is_on_fn=lambda e: e.dispatch.grid_charge_allowed,
    ),
    EmulatorBinarySensorDescription(
        key="ontladen_geblokkeerd",
        topics=(TOPIC_DISPATCH,),
        is_on_fn=lambda e: e.dispatch.discharge_blocked,
    ),
    EmulatorBinarySensorDescription(
        key="client_verbonden",
        topics=(TOPIC_CONNECTION,),
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        entity_category=EntityCategory.DIAGNOSTIC,
        is_on_fn=lambda e: e.bridge_connected(),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SolisEmulatorConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the emulator's binary sensors."""
    async_add_entities(
        EmulatorBinarySensor(entry.runtime_data, description)
        for description in BINARY_SENSORS
    )


class EmulatorBinarySensor(EmulatorEntity, BinarySensorEntity):
    """A flag from the emulator."""

    entity_description: EmulatorBinarySensorDescription

    def __init__(
        self, emulator: SolisEmulator, description: EmulatorBinarySensorDescription
    ) -> None:
        """Initialize the binary sensor."""
        super().__init__(emulator, description, "binary_sensor")

    @property
    @override
    def is_on(self) -> bool:
        """The flag."""
        return self.entity_description.is_on_fn(self.emulator)
