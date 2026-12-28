"""The emulator inside Home Assistant."""

import asyncio
from datetime import timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from pymodbus.client import AsyncModbusTcpClient
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.solis_emulator.codec import decode_s32
from custom_components.solis_emulator.const import CONF_SOURCES, DOMAIN
from custom_components.solis_emulator.dispatch import power_words
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import (
    EVENT_HOMEASSISTANT_STARTED,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import CoreState, HomeAssistant

ENTITIES = [
    "binary_sensor.solis_emulator_dispatch_actief",
    "binary_sensor.solis_emulator_netladen_toegestaan",
    "binary_sensor.solis_emulator_ontladen_geblokkeerd",
    "binary_sensor.solis_emulator_client_verbonden",
    "sensor.solis_emulator_tibber_modus",
    "sensor.solis_emulator_tibber_vermogen_gevraagd",
    "sensor.solis_emulator_tibber_vermogen_effectief",
    "sensor.solis_emulator_soc_ondergrens",
    "sensor.solis_emulator_soc_bovengrens",
    "sensor.solis_emulator_reserve_soc",
    "sensor.solis_emulator_failsafe_interval",
    "sensor.solis_emulator_laatste_dispatch",
    "sensor.solis_emulator_gemeld_huisverbruik",
    "sensor.solis_emulator_gemeld_batterijvermogen",
    "sensor.solis_emulator_geweigerde_schrijfacties",
    "sensor.solis_emulator_laatste_registerreeks",
]


async def read(client: AsyncModbusTcpClient, address: int, count: int = 1) -> list[int]:
    """Read registers, failing the test on an error."""
    response = await client.read_input_registers(address, count=count)
    assert not response.isError(), response
    return response.registers


async def test_entities(hass: HomeAssistant, setup_emulator: MockConfigEntry) -> None:
    """Every entity exists under its fixed id."""
    assert setup_emulator.state is ConfigEntryState.LOADED
    for entity_id in ENTITIES:
        assert hass.states.get(entity_id) is not None, entity_id
    assert (
        hass.states.get("binary_sensor.solis_emulator_dispatch_actief").state == "off"
    )
    assert hass.states.get("sensor.solis_emulator_tibber_modus").state == "standby"
    for flag in ("netladen_toegestaan", "ontladen_geblokkeerd"):
        assert (
            hass.states.get(f"binary_sensor.solis_emulator_{flag}").state
            == STATE_UNKNOWN
        )
    assert (
        hass.states.get("sensor.solis_emulator_tibber_vermogen_effectief").state
        == STATE_UNAVAILABLE
    )
    # 500 import + 1200 PV - 1000 charging
    assert hass.states.get("sensor.solis_emulator_gemeld_huisverbruik").state == "700"
    assert (
        hass.states.get("sensor.solis_emulator_gemeld_batterijvermogen").state == "1000"
    )


async def test_registers_follow_states(
    hass: HomeAssistant, client: AsyncModbusTcpClient
) -> None:
    """Measurements arrive in the registers, with factor and sign."""
    assert decode_s32(*await read(client, 33263, 2)) == -500
    assert await read(client, 33139, 2) == [55, 98]
    assert await read(client, 33135) == [0]
    hass.states.async_set("sensor.grid_kw", "-1.25")
    hass.states.async_set("sensor.vitapower_batterijvermogen", "800")
    await hass.async_block_till_done()
    assert decode_s32(*await read(client, 33263, 2)) == 1250
    assert await read(client, 33135) == [1]
    # Signed, as the Victron flow: + charge / - discharge.
    assert decode_s32(*await read(client, 33149, 2)) == -800
    # The BMS says 6150 W: the emulator reports 3680.
    assert await read(client, 25004, 4) == [0, 3680, 0, 3680]
    assert await read(client, 35000) == [0x2090]


async def test_stale_battery_power(
    hass: HomeAssistant, client: AsyncModbusTcpClient, freezer: FrozenDateTimeFactory
) -> None:
    """Unavailable longer than the timeout: power 0, not ready, SOC kept."""
    hass.states.async_set("sensor.vitapower_batterijvermogen", STATE_UNAVAILABLE)
    hass.states.async_set("sensor.vitapower_soc", STATE_UNAVAILABLE)
    await hass.async_block_till_done()
    # Within the timeout the last values hold.
    assert decode_s32(*await read(client, 33149, 2)) == 1000
    assert (await read(client, 25003))[0] & 1 == 1
    freezer.tick(timedelta(seconds=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert decode_s32(*await read(client, 33149, 2)) == 0
    assert (await read(client, 25003))[0] & 1 == 0
    assert await read(client, 33139) == [55]
    hass.states.async_set("sensor.vitapower_batterijvermogen", "-500")
    hass.states.async_set("sensor.vitapower_soc", "56")
    await hass.async_block_till_done()
    assert (await read(client, 25003))[0] & 1 == 1
    assert decode_s32(*await read(client, 33149, 2)) == 500


async def test_stale_battery_ac_power(
    hass: HomeAssistant,
    socket_enabled: None,
    seed_states: None,
    options: dict[str, Any],
    freezer: FrozenDateTimeFactory,
) -> None:
    """A separate AC source feeds the house load and goes to 0 when stale."""
    hass.states.async_set("sensor.vitapower_ac_vermogen", "-900")
    sources = {
        **options[CONF_SOURCES],
        "battery_ac_power": {
            "entity": "sensor.vitapower_ac_vermogen",
            "factor": 1.0,
            "invert": False,
        },
    }
    entry = MockConfigEntry(domain=DOMAIN, options={**options, CONF_SOURCES: sources})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    emulator = entry.runtime_data
    # 500 import + 1200 PV - 900 AC charge; 33149 keeps the DC value.
    assert emulator.registers[33147] == 800
    assert decode_s32(emulator.registers[33149], emulator.registers[33150]) == 1000
    assert (emulator.registers[33151], emulator.registers[33152]) == (0, 0)
    hass.states.async_set("sensor.vitapower_ac_vermogen", STATE_UNAVAILABLE)
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert emulator.registers[33147] == 1700
    assert not emulator.measurements.fresh
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_dispatch_command(
    hass: HomeAssistant, client: AsyncModbusTcpClient, freezer: FrozenDateTimeFactory
) -> None:
    """Tibber's command shows up as entities and expires with the failsafe."""
    response = await client.write_registers(
        44100, [1, 5, 0, 0xFFFF, 0xFFFF, 2, *power_words(-6000)]
    )
    # -6000 W is over the nominal 3680 W: stored as written, clamped when used.
    assert not response.isError()
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.solis_emulator_dispatch_actief").state == "on"
    assert (
        hass.states.get("sensor.solis_emulator_tibber_vermogen_gevraagd").state
        == "-6000"
    )
    assert (
        hass.states.get("sensor.solis_emulator_tibber_vermogen_effectief").state
        == "-3680"
    )
    await client.write_registers(44106, list(power_words(3000)))
    await hass.async_block_till_done()
    assert hass.states.get("sensor.solis_emulator_tibber_modus").state == "batterij"
    effective = hass.states.get("sensor.solis_emulator_tibber_vermogen_effectief")
    assert effective.state == "3000"
    assert effective.attributes["status"] == "ok"
    assert await read(client, 34504) == [0x0002]
    assert hass.states.get("sensor.solis_emulator_laatste_dispatch").state != "unknown"

    # 44108: grid charging allowed (bits 4-5 = 1); discharge block not sent.
    await client.write_register(44108, 0b01 << 4)
    await hass.async_block_till_done()
    assert (
        hass.states.get("binary_sensor.solis_emulator_netladen_toegestaan").state
        == "on"
    )
    assert (
        hass.states.get("binary_sensor.solis_emulator_ontladen_geblokkeerd").state
        == STATE_UNKNOWN
    )

    # Battery nearly full: the SOC upper limit stops charging.
    await client.write_registers(44109, [10, 55])
    await hass.async_block_till_done()
    effective = hass.states.get("sensor.solis_emulator_tibber_vermogen_effectief")
    assert effective.state == "0"
    assert effective.attributes["limited_by"] == ["soc_upper"]

    freezer.tick(timedelta(minutes=5, seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert (
        hass.states.get("binary_sensor.solis_emulator_dispatch_actief").state == "off"
    )
    assert (
        hass.states.get("sensor.solis_emulator_tibber_vermogen_effectief").state
        == STATE_UNAVAILABLE
    )
    # As the Victron flow, 34504 follows 44100 only.
    assert await read(client, 34504) == [0x0002]
    assert await read(client, 44101) == [0]


async def test_writes_to_read_registers_are_ignored(
    hass: HomeAssistant, client: AsyncModbusTcpClient
) -> None:
    """Acknowledged, not stored."""
    assert not (await client.write_register(33139, 12)).isError()
    assert await read(client, 33139) == [55]


async def test_bridge_connected(
    hass: HomeAssistant, client: AsyncModbusTcpClient
) -> None:
    """127.0.0.1 is the allowed writer in the tests."""
    await read(client, 33000)
    await hass.async_block_till_done()
    assert (
        hass.states.get("binary_sensor.solis_emulator_client_verbonden").state == "on"
    )


async def test_register_range_sensor(
    hass: HomeAssistant, client: AsyncModbusTcpClient, freezer: FrozenDateTimeFactory
) -> None:
    """The last range and the most read ones."""
    await read(client, 33000, 40)
    await read(client, 33000, 40)
    freezer.tick(timedelta(seconds=11))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    state = hass.states.get("sensor.solis_emulator_laatste_registerreeks")
    assert state.state == "FC4 33000-33039"
    assert state.attributes["top_ranges"] == {"FC4 33000-33039": 2}


async def test_unload_closes_socket(
    hass: HomeAssistant, setup_emulator: MockConfigEntry
) -> None:
    """After unloading nobody can connect."""
    port = setup_emulator.runtime_data.server.port
    assert await hass.config_entries.async_unload(setup_emulator.entry_id)
    await hass.async_block_till_done()
    assert setup_emulator.state is ConfigEntryState.NOT_LOADED
    try:
        _reader, writer = await asyncio.open_connection("127.0.0.1", port)
    except OSError:
        return
    writer.close()
    raise AssertionError("port still open")


async def test_port_in_use(
    hass: HomeAssistant,
    socket_enabled: None,
    seed_states: None,
    mock_config_entry: MockConfigEntry,
) -> None:
    """A taken port retries later."""
    blocker = await asyncio.start_server(
        lambda _r, w: w.close(), host="0.0.0.0", port=0
    )
    port = blocker.sockets[0].getsockname()[1]
    try:
        mock_config_entry.add_to_hass(hass)
        hass.config_entries.async_update_entry(
            mock_config_entry, options={**mock_config_entry.options, "port": port}
        )
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
        assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
    finally:
        blocker.close()
        await blocker.wait_closed()


async def test_missing_source_waits_before_warning(
    hass: HomeAssistant,
    socket_enabled: None,
    seed_states: None,
    options: dict[str, Any],
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """No value at the start: no warning until the stale timeout has passed."""
    hass.states.async_remove("sensor.vitapower_soc")
    entry = MockConfigEntry(domain=DOMAIN, options=options)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    emulator = entry.runtime_data
    assert not emulator.measurements.fresh
    assert "has no value" not in caplog.text
    # The value arrives in time: no warning at all.
    hass.states.async_set("sensor.vitapower_soc", "55")
    await hass.async_block_till_done()
    assert emulator.measurements.fresh
    freezer.tick(timedelta(seconds=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert "has no value" not in caplog.text
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_missing_source_warns_after_timeout(
    hass: HomeAssistant,
    socket_enabled: None,
    seed_states: None,
    options: dict[str, Any],
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Still no value after the timeout: one warning."""
    hass.states.async_remove("sensor.vitapower_soc")
    entry = MockConfigEntry(domain=DOMAIN, options=options)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert caplog.text.count("has no value 30 s after start") == 1
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_missing_source_waits_for_start(
    hass: HomeAssistant,
    socket_enabled: None,
    seed_states: None,
    options: dict[str, Any],
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """While Home Assistant starts, the timeout only begins once it has started."""
    hass.set_state(CoreState.not_running)
    hass.states.async_remove("sensor.vitapower_soc")
    entry = MockConfigEntry(domain=DOMAIN, options=options)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=120))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert "has no value" not in caplog.text
    hass.set_state(CoreState.running)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert caplog.text.count("has no value 30 s after start") == 1
    assert await hass.config_entries.async_unload(entry.entry_id)
