"""The read registers a Solis S6 hybrid inverter exposes, filled from measurements.

Addresses are decimal. Page numbers refer to Solis' "RS485_MODBUS
ESINV-33000ID Hybrid Inverter" register document. The identity and firmware
values follow pieterjanvz/victron-solis-modbus (MIT).
"""

from dataclasses import dataclass
import math

from .codec import ascii_words, s16, s32, u16, u32

# Firmware profile of pieterjanvz/victron-solis-modbus: simulated, not read
# from a real inverter.
FIRMWARE_DSP_MAJOR = 0x0F
FIRMWARE_HMI_MAJOR = 0x1B
FIRMWARE_DSP_MINOR = 0xA2
FIRMWARE_HMI_MINOR = 0xB2

REMOTE_VALID = 0xAA55

# 25003 bits (p. 41-43).
STATUS_READY = 0x01
STATUS_BMS_LIMITED = 0x02

# S32 "invalid / not connected" (p. 36).
INVALID_S32 = (0x8000, 0x0000)

# 43484-43485 defaults (p. 68).
AC_COUPLING_STOP_SOC = 60
AC_COUPLING_STOP_VOLTAGE = 500  # 0.1 V

# 33121: operating status bits (Appendix 4); BIT00 = normal operation.
OPERATING_NORMAL = 0x0001

# 33135: battery direction.
DIRECTION_CHARGING = 0
DIRECTION_DISCHARGING = 1

# Addresses Tibber reads; writes to them are acknowledged and ignored.
READ_ONLY_RANGES: tuple[tuple[int, int], ...] = (
    (25000, 25019),
    (33000, 33299),
    (34500, 34510),
    (34600, 34799),
    (35000, 35000),
    (43000, 43099),
    (43400, 43499),
)


def is_read_register(address: int) -> bool:
    """Whether an address lies in one of the emulated read blocks."""
    return any(start <= address <= end for start, end in READ_ONLY_RANGES)


@dataclass(frozen=True, kw_only=True)
class Identity:
    """What the emulator says it is."""

    model_code: int
    model_string: str
    serial_number: str
    nominal_power: int
    nominal_battery_voltage: float
    battery_power_signed: bool = False
    dispatch_version: int = 1


@dataclass(frozen=True, kw_only=True)
class Measurements:
    """Live values from Home Assistant, in the emulator's own conventions.

    grid_power: W, + import / - export.
    battery_power: W, + discharge / - charge (the VitaPower sensor's sign),
        at the battery (DC).
    battery_ac_power: the same at the AC side; battery_power when not set.
    Any value may be None: not configured, or never seen.
    """

    grid_power: float | None = None
    pv_power: float | None = None
    battery_power: float | None = None
    battery_ac_power: float | None = None
    soc: float | None = None
    soh: float | None = None
    battery_voltage: float | None = None
    battery_current: float | None = None
    battery_temperature: float | None = None
    charge_soc_limit: float | None = None
    discharge_soc_limit: float | None = None
    capacity_kwh: float | None = None
    max_charge_power: float | None = None
    max_discharge_power: float | None = None
    fresh: bool = False

    @property
    def pv(self) -> float:
        """PV power in W, never negative."""
        return max(0.0, self.pv_power or 0.0)

    @property
    def battery_ac(self) -> float:
        """Battery power at the AC side in W, + discharge / - charge."""
        if self.battery_ac_power is not None:
            return self.battery_ac_power
        return self.battery_power or 0.0

    @property
    def house_load(self) -> float:
        """House consumption in W: grid import + PV + AC battery discharge."""
        return max(0.0, (self.grid_power or 0.0) + self.pv + self.battery_ac)

    @property
    def solis_battery_power(self) -> float:
        """Battery power in the Solis convention: + charge / - discharge."""
        return -(self.battery_power or 0.0)


def available_charge_power(identity: Identity, m: Measurements) -> int:
    """What the battery can take now: nominal, or less if the BMS says so."""
    return _limit(identity.nominal_power, m.max_charge_power)


def available_discharge_power(identity: Identity, m: Measurements) -> int:
    """What the battery can give now: nominal, or less if the BMS says so."""
    return _limit(identity.nominal_power, m.max_discharge_power)


def _limit(nominal: int, bms: float | None) -> int:
    if bms is None:
        return nominal
    return max(0, min(nominal, round(bms)))


def forced_charge_soc(discharge_soc_limit: float | None) -> int:
    """43018: must stay below 43011."""
    return max(4, u16(discharge_soc_limit) - 5)


def capacity_ah(identity: Identity, capacity_kwh: float | None) -> int:
    """43019: rated capacity in Ah at the nominal battery voltage."""
    if not capacity_kwh or identity.nominal_battery_voltage <= 0:
        return 0
    return u16(capacity_kwh * 1000 / identity.nominal_battery_voltage)


def build_registers(identity: Identity, m: Measurements) -> dict[int, int]:
    """Every read register that depends on configuration or measurements.

    Dispatch registers (34504, 44100-44199) come from the dispatch state.
    Registers not in the map read as 0.
    """
    regs: dict[int, int] = {}

    def put32(address: int, pair: tuple[int, int]) -> None:
        regs[address], regs[address + 1] = pair

    # --- identity (33000-33021, 33069)
    regs[33000] = 0
    regs[33001] = FIRMWARE_DSP_MAJOR
    regs[33002] = FIRMWARE_HMI_MAJOR
    regs[33003] = 0
    for offset, word in enumerate(ascii_words(identity.serial_number, 16)):
        regs[33004 + offset] = word
    regs[33021] = FIRMWARE_DSP_MINOR
    regs[33069] = FIRMWARE_HMI_MINOR
    regs[35000] = identity.model_code

    # --- power (p. 9, 12-13, 19)
    put32(33057, u32(m.pv))
    regs[33067] = u16(identity.nominal_power / 10)
    regs[33121] = OPERATING_NORMAL if m.fresh else 0
    regs[33043] = s16(
        None if m.battery_temperature is None else m.battery_temperature * 10
    )
    regs[33133] = u16(None if m.battery_voltage is None else m.battery_voltage * 10)
    regs[33134] = u16(
        None if m.battery_current is None else abs(m.battery_current) * 10
    )
    battery_power = m.battery_power or 0.0
    regs[33135] = DIRECTION_CHARGING if battery_power < 0 else DIRECTION_DISCHARGING
    regs[33139] = u16(m.soc)
    regs[33140] = u16(m.soh)
    # 33147 is a U16 in the Solis document; with 33146 = 0 a client that
    # reads 33146-33147 as a U32 sees the same number.
    regs[33146] = 0
    regs[33147] = u16(m.house_load)
    regs[33148] = 0
    if identity.battery_power_signed:
        put32(33149, s32(m.solis_battery_power))
    else:
        put32(33149, s32(abs(battery_power)))
    # AC grid port of the inverter, + out of the port (p. 13): for an
    # AC-coupled battery that is the battery's own AC power.
    put32(33151, s32(m.battery_ac))
    put32(33263, s32(-(m.grid_power or 0.0)))

    # --- power at the other ports (p. 36)
    put32(34617, INVALID_S32)  # generator: none
    put32(34619, INVALID_S32)  # smart load: none
    # Grid-tied inverter output: the PV is already reported in 33057, so
    # reporting it here as well could count it twice.
    put32(34621, INVALID_S32)
    put32(34623, s32(m.house_load))  # grid load
    put32(34625, s32(-(m.grid_power or 0.0)))  # public grid, + export

    # --- battery settings (p. 44)
    regs[43010] = u16(m.charge_soc_limit)
    regs[43011] = u16(m.discharge_soc_limit)
    regs[43018] = forced_charge_soc(m.discharge_soc_limit)
    regs[43019] = capacity_ah(identity, m.capacity_kwh)

    # --- energy storage functions (p. 67-68): the inverter's defaults.
    regs[43483] = 0  # function control word: smart load, AC coupling... off
    regs[43484] = AC_COUPLING_STOP_SOC
    regs[43485] = AC_COUPLING_STOP_VOLTAGE
    # Maximum grid import, 100 W: default "unit rated input power".
    regs[43488] = u16(math.ceil(identity.nominal_power / 100))

    # --- remote control info (p. 41-43)
    charge = available_charge_power(identity, m)
    discharge = available_discharge_power(identity, m)
    status = 0
    if m.fresh:
        status |= STATUS_READY
    if min(charge, discharge) < identity.nominal_power:
        status |= STATUS_BMS_LIMITED
    regs[25002] = REMOTE_VALID
    regs[25003] = status
    put32(25004, u32(charge))
    put32(25006, u32(discharge))
    put32(25008, u32(identity.nominal_power))
    put32(25010, u32(identity.nominal_power))

    # --- remote dispatch capability (p. 33)
    regs[34502] = REMOTE_VALID
    regs[34503] = u16(identity.dispatch_version)
    return regs
