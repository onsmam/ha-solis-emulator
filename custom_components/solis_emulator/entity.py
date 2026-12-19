"""Base entity for the Solis Modbus Emulator."""

from dataclasses import dataclass
from typing import override

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity, EntityDescription

from .const import DEFAULT_NAME, DOMAIN, ENTITY_PREFIX
from .emulator import SolisEmulator


@dataclass(frozen=True, kw_only=True)
class EmulatorEntityDescription(EntityDescription):
    """Describe an emulator entity."""

    topics: tuple[str, ...]


class EmulatorEntity(Entity):
    """Pushed by the emulator; never polled."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    entity_description: EmulatorEntityDescription

    def __init__(
        self,
        emulator: SolisEmulator,
        description: EmulatorEntityDescription,
        platform: str,
    ) -> None:
        """Name the entity solis_emulator_<key>, whatever the language."""
        self.emulator = emulator
        self.entity_description = description
        self._attr_translation_key = description.key
        self._attr_unique_id = f"{emulator.entry.entry_id}_{description.key}"
        self.entity_id = f"{platform}.{ENTITY_PREFIX}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, emulator.entry.entry_id)},
            name=DEFAULT_NAME,
            manufacturer="Virtual",
            model=emulator.identity.model_string,
            serial_number=emulator.identity.serial_number,
        )

    @override
    async def async_added_to_hass(self) -> None:
        """Follow the emulator."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self.emulator.async_add_listener(
                self.entity_description.topics, self.async_write_ha_state
            )
        )
