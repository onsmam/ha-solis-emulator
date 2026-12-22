"""Remote Dispatch registers (44100-44199): store, validate, decode.

Solis' register document, p. 89-93. The emulator only keeps what Tibber
writes; Home Assistant automations decide whether the battery follows it.
Nothing here is retained across a restart, as on the inverter.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
import math

from .codec import decode_s32, s32
from .registers import Measurements

FIRST = 44100
LAST = 44199
# Writes in this block count as a dispatch command and restart the failsafe.
COMMAND_LAST = 44115

REG_ENABLE = 44100
REG_FAILSAFE = 44101
REG_SYSTEM_LIMITS = 44102
REG_MAX_IMPORT = 44103
REG_MAX_EXPORT = 44104
REG_MODE = 44105
REG_POWER_HIGH = 44106
REG_POWER_LOW = 44107
REG_FLAGS = 44108
REG_SOC_LOWER = 44109
REG_SOC_UPPER = 44110
REG_RESERVE_SOC = 44111
REG_PV_LIMIT = 44112

# 0xFFFF in 44103/44104 means "back to the inverter's default".
RESTORE_DEFAULT = 0xFFFF

# The Victron flow's defaults; every other register of the block starts at 0.
DEFAULTS: dict[int, int] = {
    REG_FAILSAFE: 5,
    REG_MODE: 1,
}
# Used when 44101 holds a value outside 1-1440 min.
DEFAULT_FAILSAFE = 5

# 34504 as the Victron flow: 2 while 44100 = 1, else 0.
STATUS_OFF = 0x0000
STATUS_REAL_TIME = 0x0002


class Mode(StrEnum):
    """44105 as the tibber_modus sensor shows it."""

    STANDBY = "standby"
    BATTERY = "batterij"
    PCC = "pcc"
    AC_PORT = "ac_poort"
    SELF_USE = "eigen_verbruik"
    FEED_IN = "teruglevering"
    UNKNOWN = "onbekend"


MODES: dict[int, Mode] = {
    1: Mode.STANDBY,
    2: Mode.BATTERY,
    3: Mode.PCC,
    4: Mode.AC_PORT,
    5: Mode.SELF_USE,
    6: Mode.FEED_IN,
}


class Flag(StrEnum):
    """The 2-bit fields of 44108, by their lowest bit."""

    PV_SHUTDOWN = "pv_shutdown"
    DIGITAL_OUTPUT = "digital_output"
    GRID_CHARGE = "grid_charge"
    OFF_GRID_STANDBY = "off_grid_standby"
    RESERVE = "reserve"
    DISCHARGE_BLOCK = "discharge_block"
    DEMAND_CONTROL = "demand_control"
    PV_LIMIT = "pv_limit"


FLAG_SHIFT: dict[Flag, int] = {flag: index * 2 for index, flag in enumerate(Flag)}
# Every field: 1 = on/allowed, 2 = off/not allowed, except where noted.
FLAG_ON = 1
FLAG_OFF = 2
# 44108 bits 4-5: 1 = grid charging allowed, 2 = not allowed.
GRID_CHARGE_ALLOWED = 1
GRID_CHARGE_FORBIDDEN = 2
# 44108 bits 10-11: 2 = discharging blocked.
DISCHARGE_BLOCKED = 2


class WriteStatus(StrEnum):
    """One written register or register pair: in range, or stored but not used."""

    OK = "ok"
    INVALID = "invalid"


@dataclass(frozen=True)
class WriteOutcome:
    """The result for one logical register of a write request."""

    address: int
    values: tuple[int, ...]
    status: WriteStatus
    meaning: str


class EffectiveStatus(StrEnum):
    """Why the effective power is what it is."""

    INACTIVE = "inactief"
    OK = "ok"
    UNSUPPORTED = "niet_ondersteund"


@dataclass(frozen=True)
class EffectivePower:
    """The power Home Assistant should give the battery, + charge / - discharge."""

    watts: int | None
    status: EffectiveStatus
    limited_by: tuple[str, ...] = ()


@dataclass
class DispatchState:
    """The 44100-44199 block and when it was last written."""

    nominal_power: int
    raw: dict[int, int] = field(default_factory=dict)
    flags: dict[Flag, int | None] = field(default_factory=lambda: dict.fromkeys(Flag))
    last_write: datetime | None = None

    def __post_init__(self) -> None:
        """Start from the defaults."""
        for address in range(FIRST, LAST + 1):
            self.raw.setdefault(address, DEFAULTS.get(address, 0))

    # --- reading

    def register(self, address: int, now: datetime | None = None) -> int:
        """The value a client reads back: what was written, as the Victron flow.

        44101 counts down the remaining minutes while 44100 = 1.
        """
        if address == REG_FAILSAFE and now is not None and self.enabled:
            expires = self.expires_at()
            if expires is not None:
                remaining = (expires - now).total_seconds()
                return max(0, math.ceil(remaining / 60))
        return self.raw.get(address, 0)

    @property
    def flags_word(self) -> int:
        """44108 composed from the last valid value of each field."""
        word = 0
        for flag, value in self.flags.items():
            if value is not None:
                word |= value << FLAG_SHIFT[flag]
        return word

    @property
    def enabled(self) -> bool:
        """44100."""
        return self.raw[REG_ENABLE] == 1

    @property
    def failsafe_minutes(self) -> int:
        """44101, or 5 min when it is out of range."""
        value = self.raw[REG_FAILSAFE]
        return value if 1 <= value <= 1440 else DEFAULT_FAILSAFE

    @property
    def mode_number(self) -> int:
        """44105."""
        return self.raw[REG_MODE]

    @property
    def mode(self) -> Mode:
        """44105, named."""
        return MODES.get(self.mode_number, Mode.UNKNOWN)

    @property
    def requested_power(self) -> int:
        """44106-44107 in W, + charge / - discharge in mode 2."""
        return decode_s32(self.raw[REG_POWER_HIGH], self.raw[REG_POWER_LOW]) * 10

    @property
    def soc_lower(self) -> int:
        """44109."""
        return self.raw[REG_SOC_LOWER]

    @property
    def soc_upper(self) -> int:
        """44110."""
        return self.raw[REG_SOC_UPPER]

    @property
    def soc_window(self) -> tuple[int, int]:
        """44109-44110 when 0 <= lower < upper <= 100, else no window (0-100)."""
        lower, upper = self.soc_lower, self.soc_upper
        if 0 <= lower < upper <= 100:
            return lower, upper
        return 0, 100

    @property
    def reserve_soc(self) -> int:
        """44111."""
        return self.raw[REG_RESERVE_SOC]

    @property
    def grid_charge_allowed(self) -> bool:
        """44108 bits 4-5 == 1."""
        return self.flags[Flag.GRID_CHARGE] == GRID_CHARGE_ALLOWED

    @property
    def discharge_blocked(self) -> bool:
        """44108 bits 10-11 == 2."""
        return self.flags[Flag.DISCHARGE_BLOCK] == DISCHARGE_BLOCKED

    def expires_at(self) -> datetime | None:
        """When the failsafe interval of the last write runs out."""
        if self.last_write is None:
            return None
        return self.last_write + timedelta(minutes=self.failsafe_minutes)

    def is_active(self, now: datetime) -> bool:
        """44100 on and the last command younger than the failsafe interval."""
        expires = self.expires_at()
        return self.enabled and expires is not None and now < expires

    def running_status(self, now: datetime) -> int:
        """34504, as the Victron flow: 2 while 44100 = 1, else 0."""
        return STATUS_REAL_TIME if self.enabled else STATUS_OFF

    # --- writing

    def write(
        self, address: int, values: list[int], now: datetime
    ) -> list[WriteOutcome]:
        """Store a write to 44100-44199 as written, as the Victron flow.

        Out-of-range values are stored too, so Tibber reads back what it
        wrote, but marked invalid; the effective power ignores them.
        Addresses outside the block are the caller's business.
        """
        staged = {
            address + offset: value & 0xFFFF
            for offset, value in enumerate(values)
            if FIRST <= address + offset <= LAST
        }
        outcomes: list[WriteOutcome] = []

        def current(reg: int) -> int:
            return staged.get(reg, self.raw[reg])

        def commit(regs: tuple[int, ...], valid: bool, meaning: str) -> None:
            for reg in regs:
                self.raw[reg] = staged[reg] if reg in staged else self.raw[reg]
            outcomes.append(
                WriteOutcome(
                    regs[0],
                    tuple(current(reg) for reg in regs),
                    WriteStatus.OK if valid else WriteStatus.INVALID,
                    meaning,
                )
            )

        handled: set[int] = set()
        if REG_POWER_HIGH in staged or REG_POWER_LOW in staged:
            watts = decode_s32(current(REG_POWER_HIGH), current(REG_POWER_LOW)) * 10
            commit(
                (REG_POWER_HIGH, REG_POWER_LOW),
                abs(watts) <= self.nominal_power,
                f"power {watts:+d} W",
            )
            handled |= {REG_POWER_HIGH, REG_POWER_LOW}
        if REG_SOC_LOWER in staged or REG_SOC_UPPER in staged:
            lower, upper = current(REG_SOC_LOWER), current(REG_SOC_UPPER)
            regs = tuple(r for r in (REG_SOC_LOWER, REG_SOC_UPPER) if r in staged)
            commit(regs, 0 <= lower < upper <= 100, f"SOC window {lower}-{upper} %")
            handled |= {REG_SOC_LOWER, REG_SOC_UPPER}

        for reg in sorted(staged):
            if reg in handled:
                continue
            value = staged[reg]
            if reg == REG_FLAGS:
                self.raw[reg] = value
                outcomes.append(self._write_flags(value))
                continue
            valid, meaning = _validate(reg, value)
            commit((reg,), valid, meaning)

        if any(outcome.address <= COMMAND_LAST for outcome in outcomes):
            self.last_write = now
        return outcomes

    def _write_flags(self, word: int) -> WriteOutcome:
        """Take each 2-bit field of 44108 that is 1 or 2; keep the others."""
        parts: list[str] = []
        accepted = False
        for flag, shift in FLAG_SHIFT.items():
            value = (word >> shift) & 0b11
            if value in (FLAG_ON, FLAG_OFF):
                self.flags[flag] = value
                accepted = True
                parts.append(f"{flag}={value}")
            else:
                parts.append(f"{flag}={value}(kept)")
        return WriteOutcome(
            REG_FLAGS,
            (word,),
            WriteStatus.OK if accepted else WriteStatus.INVALID,
            "flags " + " ".join(parts),
        )

    # --- what Home Assistant should do

    def effective_power(self, m: Measurements, now: datetime) -> EffectivePower:
        """Tibber's command, limited to what the battery can and may do."""
        if not self.is_active(now):
            return EffectivePower(None, EffectiveStatus.INACTIVE)
        if self.mode_number == 1:
            return EffectivePower(0, EffectiveStatus.OK)
        if self.mode_number != 2:
            return EffectivePower(None, EffectiveStatus.UNSUPPORTED)

        limited: list[str] = []
        power = float(self.requested_power)
        charge_limit = _bms_limit(self.nominal_power, m.max_charge_power)
        discharge_limit = _bms_limit(self.nominal_power, m.max_discharge_power)
        if power > charge_limit:
            power = charge_limit
            limited.append("charge_limit")
        if power < -discharge_limit:
            power = -discharge_limit
            limited.append("discharge_limit")
        if power > 0 and self.flags[Flag.GRID_CHARGE] == GRID_CHARGE_FORBIDDEN:
            surplus = max(0.0, m.pv - m.house_load)
            if power > surplus:
                power = surplus
                limited.append("no_grid_charge")
        if power < 0 and self.discharge_blocked:
            power = 0
            limited.append("discharge_blocked")
        if m.soc is not None:
            soc_lower, soc_upper = self.soc_window
            if power > 0 and m.soc >= soc_upper:
                power = 0
                limited.append("soc_upper")
            floor = max(soc_lower, m.discharge_soc_limit or 0)
            if power < 0 and m.soc <= floor:
                power = 0
                limited.append("soc_lower")
        return EffectivePower(round(power), EffectiveStatus.OK, tuple(limited))


def _bms_limit(nominal: int, bms: float | None) -> float:
    if bms is None:
        return float(nominal)
    return max(0.0, min(float(nominal), bms))


def _validate(reg: int, value: int) -> tuple[bool, str]:
    """Check one register of the block and describe it for the log."""
    match reg:
        case 44100:
            return value in (0, 1), f"remote dispatch {'on' if value == 1 else value}"
        case 44101:
            return 1 <= value <= 1440, f"failsafe {value} min"
        case 44102:
            return True, f"system limits import={value & 1} export={(value >> 1) & 1}"
        case 44103 | 44104:
            what = "import" if reg == 44103 else "export"
            if value == RESTORE_DEFAULT:
                return True, f"max {what} default"
            return True, f"max {what} {value * 100} W"
        case 44105:
            return 1 <= value <= 6, f"mode {value} ({MODES.get(value, Mode.UNKNOWN)})"
        case 44111:
            return value <= 100, f"reserve SOC {value} %"
        case 44112:
            return value <= 10000, f"PV limit {value / 100:.2f} %"
        case _:
            return True, "stored"


def power_words(watts: int) -> tuple[int, int]:
    """44106-44107 for a power in W (tests and diagnostics)."""
    return s32(watts / 10)
