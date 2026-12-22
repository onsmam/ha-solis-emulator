"""Emulate a Solis hybrid inverter over Modbus TCP, fed by Home Assistant."""

import errno
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady

from .const import DOMAIN
from .emulator import SolisEmulator

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.SELECT, Platform.SENSOR]

type SolisEmulatorConfigEntry = ConfigEntry[SolisEmulator]


async def async_setup_entry(
    hass: HomeAssistant, entry: SolisEmulatorConfigEntry
) -> bool:
    """Start the emulator."""
    emulator = SolisEmulator(hass, entry)
    try:
        await emulator.async_start()
    except OSError as err:
        await emulator.async_stop()
        key = "port_in_use" if err.errno == errno.EADDRINUSE else "cannot_listen"
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key=key,
            translation_placeholders={
                "port": str(emulator.settings.port),
                "error": str(err),
            },
        ) from err
    entry.runtime_data = emulator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: SolisEmulatorConfigEntry
) -> bool:
    """Stop the emulator and close its socket."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.async_stop()
    return unloaded
