"""Fixtures for the Solis Modbus Emulator tests."""

from collections.abc import AsyncGenerator
from typing import Any

from pymodbus.client import AsyncModbusTcpClient
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.solis_emulator.config_flow import DEFAULT_SETTINGS
from custom_components.solis_emulator.const import CONF_PORT, CONF_SOURCES, DOMAIN
from homeassistant.core import HomeAssistant

# The source entities the tests feed.
SOURCES: dict[str, dict[str, Any]] = {
    "grid_power": {"entity": "sensor.grid_kw", "factor": 1000.0, "invert": False},
    "pv_power": {"entity": "sensor.solaredge_ac_power", "factor": 1.0, "invert": False},
    "battery_power": {
        "entity": "sensor.vitapower_batterijvermogen",
        "factor": 1.0,
        "invert": False,
    },
    "battery_soc": {"entity": "sensor.vitapower_soc", "factor": 1.0, "invert": False},
    "battery_soh": {"entity": "sensor.vitapower_soh", "factor": 1.0, "invert": False},
    "battery_voltage": {"entity": "sensor.vitapower_v", "factor": 1.0, "invert": False},
    "battery_current": {"entity": "sensor.vitapower_a", "factor": 1.0, "invert": False},
    "battery_temperature": {
        "entity": "sensor.vitapower_temp",
        "factor": 1.0,
        "invert": False,
    },
    "charge_soc_limit": {
        "entity": "sensor.vitapower_max_soc",
        "factor": 1.0,
        "invert": False,
    },
    "discharge_soc_limit": {
        "entity": "sensor.vitapower_min_soc",
        "factor": 1.0,
        "invert": False,
    },
    "capacity": {"entity": "sensor.vitapower_kwh", "factor": 1.0, "invert": False},
    "max_charge_power": {
        "entity": "sensor.vitapower_max_charge",
        "factor": 1.0,
        "invert": False,
    },
    "max_discharge_power": {
        "entity": "sensor.vitapower_max_discharge",
        "factor": 1.0,
        "invert": False,
    },
}

STATES: dict[str, str] = {
    "sensor.grid_kw": "0.5",  # 500 W import
    "sensor.solaredge_ac_power": "1200",
    "sensor.vitapower_batterijvermogen": "-1000",  # charging 1000 W
    "sensor.vitapower_soc": "55",
    "sensor.vitapower_soh": "98",
    "sensor.vitapower_v": "52.3",
    "sensor.vitapower_a": "-19.1",
    "sensor.vitapower_temp": "21.4",
    "sensor.vitapower_max_soc": "100",
    "sensor.vitapower_min_soc": "10",
    "sensor.vitapower_kwh": "12.0",
    "sensor.vitapower_max_charge": "6150",
    "sensor.vitapower_max_discharge": "6150",
}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load custom_components/."""


@pytest.fixture
def options() -> dict[str, Any]:
    """Options with a random port, 127.0.0.1 as the writer."""
    return {
        **DEFAULT_SETTINGS,
        CONF_PORT: 0,
        "allowed_writers": ["127.0.0.1"],
        CONF_SOURCES: SOURCES,
    }


@pytest.fixture
def mock_config_entry(options: dict[str, Any]) -> MockConfigEntry:
    """A configured emulator."""
    return MockConfigEntry(domain=DOMAIN, title="Solis Emulator", options=options)


@pytest.fixture
def seed_states(hass: HomeAssistant) -> None:
    """Give the source entities a value."""
    for entity_id, state in STATES.items():
        hass.states.async_set(entity_id, state)


@pytest.fixture
async def setup_emulator(
    hass: HomeAssistant,
    socket_enabled: None,
    seed_states: None,
    mock_config_entry: MockConfigEntry,
) -> MockConfigEntry:
    """Set the emulator up."""
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    return mock_config_entry


@pytest.fixture
async def client(
    hass: HomeAssistant, setup_emulator: MockConfigEntry
) -> AsyncGenerator[AsyncModbusTcpClient]:
    """A Modbus client connected to the emulator."""
    port = setup_emulator.runtime_data.server.port
    modbus = AsyncModbusTcpClient("127.0.0.1", port=port, timeout=2, retries=0)
    assert await modbus.connect()
    yield modbus
    modbus.close()
