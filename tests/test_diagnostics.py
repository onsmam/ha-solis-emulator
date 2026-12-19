"""Diagnostics download."""

from pymodbus.client import AsyncModbusTcpClient
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.diagnostics import (
    get_diagnostics_for_config_entry,
)
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from homeassistant.core import HomeAssistant


async def test_diagnostics(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    setup_emulator: MockConfigEntry,
    client: AsyncModbusTcpClient,
) -> None:
    """Registers and the request log."""
    await client.read_input_registers(33139, count=2)
    await client.write_register(44100, 1)
    diagnostics = await get_diagnostics_for_config_entry(
        hass, hass_client, setup_emulator
    )
    assert diagnostics["registers"]["33139"] == 55
    assert diagnostics["registers"]["44100"] == 1
    assert diagnostics["dispatch"]["active"] is True
    assert [r["fc"] for r in diagnostics["requests"]] == [4, 6]
    assert diagnostics["requests"][1]["status"] == "ok"
    assert diagnostics["read_ranges"] == {"FC4 33139-33140": 1}
