"""Select of the Solis Modbus Emulator: who controls the battery."""

from dataclasses import dataclass
from typing import override

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import SolisEmulatorConfigEntry
from .emulator import SolisEmulator
from .entity import EmulatorEntity, EmulatorEntityDescription

PARALLEL_UPDATES = 0

# Read by your automations; the emulator itself does not act on it, and
# Tibber's writes are accepted whatever is chosen.
CONTROL_DAO = "dao"
CONTROL_TIBBER = "tibber"
CONTROL_AUTO = "auto"  # Tibber during Grid Rewards, else DAO
CONTROL_OPTIONS = [CONTROL_DAO, CONTROL_TIBBER, CONTROL_AUTO]
CONTROL_DEFAULT = CONTROL_AUTO


@dataclass(frozen=True, kw_only=True)
class EmulatorSelectDescription(EmulatorEntityDescription, SelectEntityDescription):
    """Describe an emulator select."""


CONTROL = EmulatorSelectDescription(key="besturing", topics=(), options=CONTROL_OPTIONS)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SolisEmulatorConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the select."""
    async_add_entities([ControlSelect(entry.runtime_data, CONTROL)])


class ControlSelect(EmulatorEntity, SelectEntity, RestoreEntity):
    """DAO, Tibber or auto; kept across restarts."""

    entity_description: EmulatorSelectDescription

    def __init__(
        self, emulator: SolisEmulator, description: EmulatorSelectDescription
    ) -> None:
        """Start at the default until the last state is restored."""
        super().__init__(emulator, description, "select")
        self._attr_current_option = CONTROL_DEFAULT

    @override
    async def async_added_to_hass(self) -> None:
        """Restore the last choice."""
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state in CONTROL_OPTIONS:
            self._attr_current_option = last.state

    @override
    async def async_select_option(self, option: str) -> None:
        """Remember the choice."""
        self._attr_current_option = option
        self.async_write_ha_state()
