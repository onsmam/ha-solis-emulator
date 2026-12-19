"""Diagnostics download: every register and the recent requests."""

from dataclasses import asdict
from typing import Any

from homeassistant.core import HomeAssistant

from . import SolisEmulatorConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: SolisEmulatorConfigEntry
) -> dict[str, Any]:
    """Return the emulator's state."""
    emulator = entry.runtime_data
    dispatch = emulator.dispatch
    return {
        "options": dict(entry.options),
        "measurements": asdict(emulator.measurements),
        "dispatch": {
            "active": emulator.is_active(),
            "last_write": dispatch.last_write.isoformat()
            if dispatch.last_write
            else None,
            "flags": {str(flag): value for flag, value in dispatch.flags.items()},
            "effective_power": asdict(emulator.effective_power()),
        },
        "registers": emulator.snapshot(),
        "connected": sorted(emulator.server.connected_ips),
        "refused_writes": emulator.log.refused_writes,
        "unit_ids": {str(unit): n for unit, n in emulator.log.unit_ids.items()},
        "read_ranges": dict(emulator.log.ranges.most_common()),
        "requests": [record.as_dict() for record in emulator.log.records],
    }
