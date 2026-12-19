"""Config and options flow."""

from collections.abc import Generator
from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.solis_emulator.const import DOMAIN
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

SETTINGS = {
    "port": 1502,
    "allowed_writers": ["192.168.1.161"],
    "allowed_readers": [],
    "unit_ids": ["1"],
    "model_code": "0x2091",
    "model_string": "Solis S6-EH1P",
    "serial_number": "S2WLSTEMU000001",
    "nominal_power": 3680,
    "nominal_battery_voltage": 38.4,
    "stale_timeout": 30,
    "battery_power_signed": False,
    "dispatch_version": 1,
}


@pytest.fixture
def port_free() -> Generator[AsyncMock]:
    """Pretend every port can be bound."""
    with patch(
        "custom_components.solis_emulator.config_flow._async_test_port",
        return_value=None,
    ) as mock:
        yield mock


@pytest.fixture
def no_setup() -> Generator[AsyncMock]:
    """Do not start the emulator."""
    with patch(
        "custom_components.solis_emulator.async_setup_entry", return_value=True
    ) as mock:
        yield mock


def sources_input() -> dict:
    """Every section, only grid and SOC filled in."""
    from custom_components.solis_emulator.const import SOURCES  # noqa: PLC0415

    data = {key: {"factor": 1.0, "invert": False} for key in SOURCES}
    data["grid_power"] = {"entity": "sensor.grid_kw", "factor": 1000.0, "invert": False}
    data["battery_soc"] = {
        "entity": "sensor.vitapower_soc",
        "factor": 1.0,
        "invert": False,
    }
    return data


async def test_user_flow(
    hass: HomeAssistant, port_free: AsyncMock, no_setup: AsyncMock
) -> None:
    """Settings, then sources, then an entry with everything in its options."""
    hass.states.async_set("sensor.vitapower_soc", "50")
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], SETTINGS)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "sources"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], sources_input()
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    options = result["result"].options
    assert options["port"] == 1502
    assert options["unit_ids"] == [1]
    assert options["model_code"] == "0x2091"
    assert options["sources"]["grid_power"]["factor"] == 1000.0
    assert "entity" not in options["sources"]["pv_power"]
    port_free.assert_awaited_once_with(1502)


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ("allowed_writers", ["not-an-ip"], "invalid_ip"),
        ("unit_ids", ["300"], "invalid_unit_id"),
        ("model_code", "0xZZ", "invalid_model_code"),
        ("serial_number", "é", "invalid_serial"),
    ],
)
async def test_user_flow_errors(
    hass: HomeAssistant, port_free: AsyncMock, field: str, value, error: str
) -> None:
    """Field errors keep the form open."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**SETTINGS, field: value}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {field: error}


async def test_port_in_use(hass: HomeAssistant) -> None:
    """The port test's error reaches the form."""
    with patch(
        "custom_components.solis_emulator.config_flow._async_test_port",
        return_value="port_in_use",
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], SETTINGS
        )
    assert result["errors"] == {"port": "port_in_use"}


async def test_single_instance(hass: HomeAssistant) -> None:
    """Only one emulator."""
    MockConfigEntry(domain=DOMAIN, options=SETTINGS).add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "single_instance_allowed"


async def test_options_flow(
    hass: HomeAssistant, port_free: AsyncMock, no_setup: AsyncMock
) -> None:
    """Everything can be changed; the same port is not tested again."""
    entry = MockConfigEntry(
        domain=DOMAIN, options={**SETTINGS, "sources": sources_input()}
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["step_id"] == "init"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**SETTINGS, "nominal_power": 3000}
    )
    assert result["step_id"] == "sources"
    port_free.assert_not_awaited()
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], sources_input()
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["nominal_power"] == 3000
    assert entry.options["sources"]["grid_power"]["entity"] == "sensor.grid_kw"
