"""Remote Dispatch: validation, failsafe and the effective power."""

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.solis_emulator.dispatch import (
    DispatchState,
    EffectiveStatus,
    Flag,
    Mode,
    WriteStatus,
    power_words,
)
from custom_components.solis_emulator.registers import Measurements

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
M = Measurements(
    grid_power=0.0,
    pv_power=0.0,
    battery_power=0.0,
    soc=50,
    discharge_soc_limit=10,
    max_charge_power=6150,
    max_discharge_power=6150,
    fresh=True,
)


def flags(**fields: int) -> int:
    """Compose 44108."""
    shifts = {flag.value: index * 2 for index, flag in enumerate(Flag)}
    return sum(value << shifts[name] for name, value in fields.items())


def command(state: DispatchState, watts: int, mode: int = 2, minutes: int = 5) -> None:
    """Write a whole command block like Tibber would."""
    state.write(44100, [1, minutes, 0, 0xFFFF, 0xFFFF, mode, *power_words(watts)], NOW)


@pytest.fixture
def state() -> DispatchState:
    """A fresh dispatch block."""
    return DispatchState(3680)


def test_defaults(state: DispatchState) -> None:
    """After a restart: dispatch off, standby, never written."""
    assert state.register(44100) == 0
    assert state.register(44101) == 5
    assert state.register(44105) == 1
    assert state.mode is Mode.STANDBY
    assert state.running_status(NOW) == 0x0000
    assert not state.is_active(NOW)
    assert state.effective_power(M, NOW).status is EffectiveStatus.INACTIVE


def test_charge_command(state: DispatchState) -> None:
    """Mode 2, +2000 W."""
    command(state, 2000)
    assert state.requested_power == 2000
    assert state.is_active(NOW)
    assert state.running_status(NOW) == 0x0202
    assert state.effective_power(M, NOW).watts == 2000


def test_discharge_command(state: DispatchState) -> None:
    """Negative power is a discharge."""
    command(state, -3000)
    assert state.register(44106) == 0xFFFF
    assert state.effective_power(M, NOW).watts == -3000


def test_failsafe_expires(state: DispatchState) -> None:
    """No command for the failsafe interval: default control."""
    command(state, 2000, minutes=5)
    later = NOW + timedelta(minutes=5)
    assert not state.is_active(later)
    assert state.running_status(later) == 0x0101
    assert state.effective_power(M, later).watts is None


def test_heartbeat_restarts_failsafe(state: DispatchState) -> None:
    """Any valid write in 44100-44115 restarts the interval."""
    command(state, 2000, minutes=5)
    state.write(44101, [5], NOW + timedelta(minutes=4))
    assert state.is_active(NOW + timedelta(minutes=8))


def test_disable(state: DispatchState) -> None:
    """44100 = 0 switches it off at once."""
    command(state, 2000)
    state.write(44100, [0], NOW)
    assert not state.is_active(NOW)
    assert state.running_status(NOW) == 0x0101


def test_power_over_nominal_is_invalid(state: DispatchState) -> None:
    """The previous valid power stays."""
    command(state, 2000)
    outcomes = state.write(44106, list(power_words(5000)), NOW)
    assert [o.status for o in outcomes] == [WriteStatus.INVALID]
    assert state.requested_power == 2000


def test_single_word_power_write(state: DispatchState) -> None:
    """FC6 to one half combines with the stored other half."""
    command(state, 2000)
    state.write(44107, [100], NOW)  # 100 x 10 W
    assert state.requested_power == 1000


@pytest.mark.parametrize(
    ("address", "value"),
    [(44100, 2), (44101, 0), (44101, 1441), (44105, 0), (44105, 7), (44111, 101)],
)
def test_invalid_values_keep_previous(
    state: DispatchState, address: int, value: int
) -> None:
    """Out-of-range values are refused."""
    before = state.register(address)
    outcomes = state.write(address, [value], NOW)
    assert outcomes[0].status is WriteStatus.INVALID
    assert state.register(address) == before
    assert state.last_write is None


def test_soc_window(state: DispatchState) -> None:
    """Lower must stay below upper."""
    assert state.write(44109, [20, 90], NOW)[0].status is WriteStatus.OK
    assert (state.soc_lower, state.soc_upper) == (20, 90)
    assert state.write(44109, [95], NOW)[0].status is WriteStatus.INVALID
    assert state.soc_lower == 20
    assert state.write(44109, [60, 50], NOW)[0].status is WriteStatus.INVALID
    assert (state.soc_lower, state.soc_upper) == (20, 90)


def test_flags_keep_invalid_fields(state: DispatchState) -> None:
    """0 and 3 in a 2-bit field keep that field's last valid value."""
    state.write(44108, [flags(grid_charge=1, discharge_block=1)], NOW)
    assert state.grid_charge_allowed
    assert not state.discharge_blocked
    state.write(44108, [flags(grid_charge=3, discharge_block=2)], NOW)
    assert state.grid_charge_allowed  # 3: kept
    assert state.discharge_blocked
    state.write(44108, [0], NOW)
    assert state.grid_charge_allowed
    assert state.discharge_blocked
    assert state.register(44108) == flags(grid_charge=1, discharge_block=2)


def test_all_zero_flags_is_invalid(state: DispatchState) -> None:
    """Nothing valid in it."""
    assert state.write(44108, [0], NOW)[0].status is WriteStatus.INVALID


def test_restore_default_import_limit(state: DispatchState) -> None:
    """0xFFFF is accepted."""
    state.write(44103, [30], NOW)
    assert state.register(44103) == 30
    state.write(44103, [0xFFFF], NOW)
    assert state.register(44103) == 0xFFFF


def test_schedule_block_is_stored_without_refreshing(state: DispatchState) -> None:
    """44116-44199 only store."""
    state.write(44116, [1, 2, 3], NOW)
    assert state.register(44118) == 3
    assert state.last_write is None


def test_mode_standby_is_zero(state: DispatchState) -> None:
    """Mode 1."""
    command(state, 0, mode=1)
    assert state.effective_power(M, NOW).watts == 0


@pytest.mark.parametrize("mode", [3, 4, 5, 6])
def test_unsupported_modes(state: DispatchState, mode: int) -> None:
    """Kept, but not turned into a power."""
    command(state, 1000, mode=mode)
    effective = state.effective_power(M, NOW)
    assert effective.watts is None
    assert effective.status is EffectiveStatus.UNSUPPORTED


def test_bms_limit(state: DispatchState) -> None:
    """A full battery takes less."""
    command(state, 3000)
    m = Measurements(**{**M.__dict__, "max_charge_power": 1054})
    effective = state.effective_power(m, NOW)
    assert effective.watts == 1054
    assert effective.limited_by == ("charge_limit",)


def test_no_grid_charging_limits_to_surplus(state: DispatchState) -> None:
    """Grid charging forbidden: only the PV surplus."""
    command(state, 3000)
    state.write(44108, [flags(grid_charge=2)], NOW)
    # PV 2000, house = grid 500 + 2000 + battery 0 = 2500: no surplus.
    m = Measurements(**{**M.__dict__, "grid_power": 500.0, "pv_power": 2000.0})
    assert state.effective_power(m, NOW).watts == 0
    # Exporting 1500 W: house = -1500 + 2000 = 500, surplus 1500.
    m = Measurements(**{**M.__dict__, "grid_power": -1500.0, "pv_power": 2000.0})
    assert state.effective_power(m, NOW).watts == 1500


def test_discharge_blocked(state: DispatchState) -> None:
    """Bits 10-11 = 2."""
    command(state, -2000)
    state.write(44108, [flags(discharge_block=2)], NOW)
    assert state.effective_power(M, NOW).watts == 0


def test_soc_limits(state: DispatchState) -> None:
    """No charging above the upper limit, no discharging at the floor."""
    state.write(44109, [20, 80], NOW)
    command(state, 2000)
    full = Measurements(**{**M.__dict__, "soc": 80})
    assert state.effective_power(full, NOW).watts == 0
    command(state, -2000)
    empty = Measurements(**{**M.__dict__, "soc": 20})
    assert state.effective_power(empty, NOW).watts == 0
    # The battery's own discharge limit counts too.
    state.write(44109, [5], NOW)
    low = Measurements(**{**M.__dict__, "soc": 10})
    assert state.effective_power(low, NOW).watts == 0
