"""The read register map."""

from custom_components.solis_emulator.codec import decode_s32, decode_u32
from custom_components.solis_emulator.registers import (
    Identity,
    Measurements,
    build_registers,
)

IDENTITY = Identity(
    model_code=0x2090,
    model_string="Solis S6-EH1P",
    serial_number="S2WLSTEMU000001",
    nominal_power=3680,
    nominal_battery_voltage=38.4,
)

CHARGING = Measurements(
    grid_power=500.0,  # importing
    pv_power=1200.0,
    battery_power=-1000.0,  # charging
    soc=55,
    soh=98,
    battery_voltage=52.3,
    battery_current=-19.1,
    battery_temperature=-2.5,
    charge_soc_limit=100,
    discharge_soc_limit=10,
    capacity_kwh=12.0,
    max_charge_power=6150,
    max_discharge_power=6150,
    fresh=True,
)


def s32_at(regs: dict[int, int], address: int) -> int:
    """Read a signed 32-bit value from the map."""
    return decode_s32(regs[address], regs[address + 1])


def u32_at(regs: dict[int, int], address: int) -> int:
    """Read an unsigned 32-bit value from the map."""
    return decode_u32(regs[address], regs[address + 1])


def test_power_registers() -> None:
    """PV, grid (+ export), house load and battery."""
    regs = build_registers(IDENTITY, CHARGING)
    assert u32_at(regs, 33057) == 1200
    assert s32_at(regs, 33263) == -500  # import is negative in Solis
    assert regs[33147] == 500 + 1200 - 1000
    assert regs[33146] == 0
    assert regs[33135] == 0  # charging
    assert s32_at(regs, 33149) == 1000  # absolute
    assert regs[33148] == 0


def test_signed_battery_power() -> None:
    """Optionally + charge / - discharge."""
    identity = Identity(**{**IDENTITY.__dict__, "battery_power_signed": True})
    assert s32_at(build_registers(identity, CHARGING), 33149) == 1000
    discharging = Measurements(**{**CHARGING.__dict__, "battery_power": 800.0})
    regs = build_registers(identity, discharging)
    assert s32_at(regs, 33149) == -800
    assert regs[33135] == 1


def test_battery_registers() -> None:
    """Scaling of voltage, current, temperature, SOC, SOH."""
    regs = build_registers(IDENTITY, CHARGING)
    assert regs[33133] == 523
    assert regs[33134] == 191
    assert regs[33043] == 0x10000 - 25
    assert regs[33139] == 55
    assert regs[33140] == 98


def test_settings_registers() -> None:
    """43010-43019."""
    regs = build_registers(IDENTITY, CHARGING)
    assert regs[43010] == 100
    assert regs[43011] == 10
    assert regs[43018] == 5
    assert regs[43019] == 313  # 12000 Wh / 38.4 V = 312.5 -> 313


def test_forced_charge_soc_floor() -> None:
    """43018 never drops below 4."""
    m = Measurements(**{**CHARGING.__dict__, "discharge_soc_limit": 5})
    assert build_registers(IDENTITY, m)[43018] == 4


def test_nominal_and_limits() -> None:
    """Report 3680 W even when the BMS claims more."""
    regs = build_registers(IDENTITY, CHARGING)
    assert regs[33067] == 368
    assert u32_at(regs, 25004) == 3680
    assert u32_at(regs, 25006) == 3680
    assert u32_at(regs, 25008) == 3680
    assert u32_at(regs, 25010) == 3680
    assert regs[25002] == 0xAA55
    assert regs[25003] == 0b01  # ready, not limited


def test_bms_limited() -> None:
    """A full battery lowers the charge limit and sets bit 1."""
    m = Measurements(**{**CHARGING.__dict__, "max_charge_power": 1054})
    regs = build_registers(IDENTITY, m)
    assert u32_at(regs, 25004) == 1054
    assert regs[25003] == 0b11


def test_not_fresh() -> None:
    """Stale sources clear the ready bit."""
    m = Measurements(**{**CHARGING.__dict__, "fresh": False})
    regs = build_registers(IDENTITY, m)
    assert regs[25003] & 1 == 0
    assert regs[33121] == 0


def test_operating_status() -> None:
    """33121 BIT00: normal operation while the sources are fresh."""
    assert build_registers(IDENTITY, CHARGING)[33121] == 0x0001


def test_identity() -> None:
    """Model code, serial, firmware and dispatch capability."""
    regs = build_registers(IDENTITY, CHARGING)
    assert regs[35000] == 0x2090
    assert regs[33004] == (ord("S") << 8) | ord("2")
    assert regs[33001] == 0x0F
    assert regs[33021] == 0xA2
    assert regs[34502] == 0xAA55
    assert regs[34503] == 1


def test_house_load_never_negative() -> None:
    """Export larger than PV + discharge still reads 0."""
    m = Measurements(grid_power=-3000.0, pv_power=1000.0, battery_power=0.0)
    assert build_registers(IDENTITY, m)[33147] == 0


def test_ac_grid_port() -> None:
    """33151-33152: the battery's AC power, + out of the port."""
    assert s32_at(build_registers(IDENTITY, CHARGING), 33151) == -1000
    discharging = Measurements(**{**CHARGING.__dict__, "battery_power": 800.0})
    assert s32_at(build_registers(IDENTITY, discharging), 33151) == 800


def test_battery_ac_power() -> None:
    """DC power in 33149, AC power for the house load and 33151."""
    m = Measurements(
        **{**CHARGING.__dict__, "battery_power": 1080.0, "battery_ac_power": 1000.0}
    )
    regs = build_registers(IDENTITY, m)
    assert s32_at(regs, 33149) == 1080
    assert regs[33135] == 1
    assert s32_at(regs, 33151) == 1000
    # 500 import + 1200 PV + 1000 AC discharge
    assert regs[33147] == 2700
    assert s32_at(regs, 34623) == 2700


def test_other_ports() -> None:
    """34617-34626: no generator, smart load or grid-tied inverter."""
    regs = build_registers(IDENTITY, CHARGING)
    for address in (34617, 34619, 34621):
        assert (regs[address], regs[address + 1]) == (0x8000, 0x0000)
    assert s32_at(regs, 34623) == 700
    assert s32_at(regs, 34625) == -500


def test_energy_storage_functions() -> None:
    """43483-43488: the inverter's defaults."""
    regs = build_registers(IDENTITY, CHARGING)
    assert regs[43483] == 0
    assert regs[43484] == 60
    assert regs[43485] == 500
    assert regs[43488] == 37  # 3680 W rounded up to 100 W
