"""The emulator: Home Assistant states in, Modbus registers out.

Tibber's commands are kept as entity values; nothing is sent to the battery.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import (
    CALLBACK_TYPE,
    CoreState,
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.helpers.event import async_call_later, async_track_state_change_event
from homeassistant.helpers.start import async_at_started
from homeassistant.util import dt as dt_util

from .codec import parse_model_code, words
from .const import (
    CONF_ALLOWED_READERS,
    CONF_ALLOWED_WRITERS,
    CONF_BATTERY_POWER_SIGNED,
    CONF_DISPATCH_VERSION,
    CONF_ENTITY,
    CONF_FACTOR,
    CONF_INVERT,
    CONF_MODEL_CODE,
    CONF_MODEL_STRING,
    CONF_NOMINAL_BATTERY_VOLTAGE,
    CONF_NOMINAL_POWER,
    CONF_PORT,
    CONF_SERIAL,
    CONF_SOURCES,
    CONF_STALE_TIMEOUT,
    CONF_UNIT_IDS,
    DEFAULT_DISPATCH_VERSION,
    DEFAULT_MODEL_CODE,
    DEFAULT_MODEL_STRING,
    DEFAULT_NOMINAL_BATTERY_VOLTAGE,
    DEFAULT_NOMINAL_POWER,
    DEFAULT_PORT,
    DEFAULT_SERIAL,
    DEFAULT_STALE_TIMEOUT,
    REQUEST_LOG_SIZE,
    SOURCE_BATTERY_AC_POWER,
    SOURCE_BATTERY_POWER,
    SOURCES,
)
from .dispatch import (
    FIRST as DISPATCH_FIRST,
    LAST as DISPATCH_LAST,
    DispatchState,
    EffectivePower,
    WriteStatus,
)
from .registers import Identity, Measurements, build_registers, is_read_register
from .server import AccessPolicy, ModbusTcpServer, RequestLog

_LOGGER = logging.getLogger(__name__)

# Listener topics.
TOPIC_MEASUREMENTS = "measurements"
TOPIC_DISPATCH = "dispatch"
TOPIC_CONNECTION = "connection"
TOPIC_READ = "read"
TOPIC_REFUSED = "refused"

# Measurements field per source key.
_FIELDS = {
    "grid_power": "grid_power",
    "pv_power": "pv_power",
    "battery_power": "battery_power",
    "battery_ac_power": "battery_ac_power",
    "battery_soc": "soc",
    "battery_soh": "soh",
    "battery_voltage": "battery_voltage",
    "battery_current": "battery_current",
    "battery_temperature": "battery_temperature",
    "charge_soc_limit": "charge_soc_limit",
    "discharge_soc_limit": "discharge_soc_limit",
    "capacity": "capacity_kwh",
    "max_charge_power": "max_charge_power",
    "max_discharge_power": "max_discharge_power",
}


@dataclass(frozen=True)
class Source:
    """One Home Assistant entity feeding the emulator."""

    key: str
    entity_id: str
    factor: float = 1.0
    invert: bool = False

    def convert(self, state: State | None) -> float | None:
        """The state as a number in the emulator's convention, or None."""
        if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return None
        try:
            value = float(state.state) * self.factor
        except ValueError:
            return None
        return -value if self.invert else value


@dataclass(frozen=True, kw_only=True)
class Settings:
    """The config entry's options, parsed."""

    port: int
    writers: frozenset[str]
    readers: frozenset[str]
    unit_ids: frozenset[int]
    identity: Identity
    stale_timeout: int
    sources: tuple[Source, ...]

    @classmethod
    def from_options(cls, options: Mapping[str, Any]) -> Settings:
        """Read the options the config flow stored."""
        sources = []
        for key, section in (options.get(CONF_SOURCES) or {}).items():
            if key in SOURCES and section.get(CONF_ENTITY):
                sources.append(
                    Source(
                        key,
                        section[CONF_ENTITY],
                        float(section.get(CONF_FACTOR, 1.0)),
                        bool(section.get(CONF_INVERT, False)),
                    )
                )
        return cls(
            port=int(options.get(CONF_PORT, DEFAULT_PORT)),
            writers=frozenset(options.get(CONF_ALLOWED_WRITERS) or ()),
            readers=frozenset(options.get(CONF_ALLOWED_READERS) or ()),
            unit_ids=frozenset(int(u) for u in options.get(CONF_UNIT_IDS) or ()),
            identity=Identity(
                model_code=parse_model_code(
                    options.get(CONF_MODEL_CODE, DEFAULT_MODEL_CODE)
                ),
                model_string=options.get(CONF_MODEL_STRING, DEFAULT_MODEL_STRING),
                serial_number=options.get(CONF_SERIAL, DEFAULT_SERIAL),
                nominal_power=int(
                    options.get(CONF_NOMINAL_POWER, DEFAULT_NOMINAL_POWER)
                ),
                nominal_battery_voltage=float(
                    options.get(
                        CONF_NOMINAL_BATTERY_VOLTAGE, DEFAULT_NOMINAL_BATTERY_VOLTAGE
                    )
                ),
                battery_power_signed=bool(options.get(CONF_BATTERY_POWER_SIGNED, True)),
                dispatch_version=int(
                    options.get(CONF_DISPATCH_VERSION, DEFAULT_DISPATCH_VERSION)
                ),
            ),
            stale_timeout=int(options.get(CONF_STALE_TIMEOUT, DEFAULT_STALE_TIMEOUT)),
            sources=tuple(sources),
        )


class SolisEmulator:
    """Owns the server, the register image and the dispatch state."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Set up from the entry's options; start with async_start."""
        self.hass = hass
        self.entry = entry
        self.settings = Settings.from_options(entry.options)
        self.identity = self.settings.identity
        self.dispatch = DispatchState(self.identity.nominal_power)
        self.log = RequestLog(REQUEST_LOG_SIZE)
        self.server = ModbusTcpServer(
            self,
            AccessPolicy(
                writers=self.settings.writers,
                readers=self.settings.readers,
                unit_ids=self.settings.unit_ids,
            ),
            port=self.settings.port,
            log=self.log,
            on_change=self._async_notify,
            now=dt_util.utcnow,
        )
        self._values: dict[str, float | None] = dict.fromkeys(SOURCES)
        self._stale: set[str] = set()
        self._stale_timers: dict[str, CALLBACK_TYPE] = {}
        # Sources that never had a value: warned about only when they still
        # have none `stale_timeout` s after Home Assistant has started.
        self._missing_timers: dict[str, CALLBACK_TYPE] = {}
        self._warned: set[str] = set()
        self._failsafe_timer: CALLBACK_TYPE | None = None
        self._was_active = False
        self._listeners: dict[str, list[Callable[[], None]]] = {}
        self._unsubscribe: list[CALLBACK_TYPE] = []
        self.measurements = Measurements()
        self.registers: dict[int, int] = {}

    # --- lifecycle

    async def async_start(self) -> None:
        """Read the sources, follow them, and listen. Raises OSError."""
        for source in self.settings.sources:
            self._update_source(source, self.hass.states.get(source.entity_id))
        self._rebuild()
        by_entity = {source.entity_id: source for source in self.settings.sources}
        if by_entity:
            self._unsubscribe.append(
                async_track_state_change_event(
                    self.hass,
                    list(by_entity),
                    callback(
                        lambda event: self._async_source_changed(
                            by_entity[event.data["entity_id"]], event
                        )
                    ),
                )
            )
        await self.server.async_start()

    async def async_stop(self) -> None:
        """Stop listening and following."""
        for unsubscribe in self._unsubscribe:
            unsubscribe()
        self._unsubscribe.clear()
        for timers in (self._stale_timers, self._missing_timers):
            for cancel in timers.values():
                cancel()
            timers.clear()
        if self._failsafe_timer is not None:
            self._failsafe_timer()
            self._failsafe_timer = None
        await self.server.async_stop()

    # --- listeners

    @callback
    def async_add_listener(
        self, topics: tuple[str, ...], update: Callable[[], None]
    ) -> CALLBACK_TYPE:
        """Call `update` when anything in `topics` changes."""
        for topic in topics:
            self._listeners.setdefault(topic, []).append(update)

        @callback
        def remove() -> None:
            for topic in topics:
                self._listeners[topic].remove(update)

        return remove

    @callback
    def _async_notify(self, topic: str) -> None:
        for update in list(self._listeners.get(topic, ())):
            update()

    # --- sources

    def _update_source(self, source: Source, state: State | None) -> None:
        value = source.convert(state)
        key = source.key
        if value is not None:
            self._values[key] = value
            for timers in (self._stale_timers, self._missing_timers):
                if cancel := timers.pop(key, None):
                    cancel()
            self._stale.discard(key)
            if key in self._warned:
                self._warned.discard(key)
                _LOGGER.info("Source %s (%s) is back", key, source.entity_id)
            return
        if key in self._stale or key in self._stale_timers:
            return
        if self._values[key] is None:
            # Never had a value: nothing to keep. Wait before warning, as
            # the source's own integration may still be starting.
            self._stale.add(key)
            self._wait_for_value(source)
            return
        self._stale_timers[key] = async_call_later(
            self.hass,
            self.settings.stale_timeout,
            callback(lambda _now: self._async_mark_stale(source)),
        )

    def _wait_for_value(self, source: Source) -> None:
        """Warn if `source` still has no value a while after the start."""
        key = source.key

        @callback
        def warn(_now: datetime) -> None:
            self._missing_timers.pop(key, None)
            if self._values[key] is None:
                self._warned.add(key)
                _LOGGER.warning(
                    "Source %s (%s) has no value %s s after start",
                    key,
                    source.entity_id,
                    self.settings.stale_timeout,
                )

        def wait() -> CALLBACK_TYPE:
            return async_call_later(self.hass, self.settings.stale_timeout, warn)

        @callback
        def started(_hass: HomeAssistant) -> None:
            if key in self._missing_timers:
                self._missing_timers[key] = wait()

        if self.hass.state is CoreState.running:
            self._missing_timers[key] = wait()
        else:
            self._missing_timers[key] = async_at_started(self.hass, started)

    @callback
    def _async_mark_stale(self, source: Source) -> None:
        self._stale_timers.pop(source.key, None)
        self._stale.add(source.key)
        self._warned.add(source.key)
        _LOGGER.warning(
            "Source %s (%s) unavailable for over %s s",
            source.key,
            source.entity_id,
            self.settings.stale_timeout,
        )
        self._rebuild()
        self._async_notify(TOPIC_MEASUREMENTS)

    @callback
    def _async_source_changed(
        self, source: Source, event: Event[EventStateChangedData]
    ) -> None:
        self._update_source(source, event.data["new_state"])
        self._rebuild()
        self._async_notify(TOPIC_MEASUREMENTS)

    def _rebuild(self) -> None:
        """Recompute the measurements and the register image."""
        values = {_FIELDS[key]: value for key, value in self._values.items()}
        for key in (SOURCE_BATTERY_POWER, SOURCE_BATTERY_AC_POWER):
            if key in self._stale:
                values[_FIELDS[key]] = 0.0
        configured = {source.key for source in self.settings.sources}
        fresh = bool(configured) and not (configured & self._stale)
        self.measurements = replace(Measurements(**values), fresh=fresh)
        self.registers = build_registers(self.identity, self.measurements)

    # --- RegisterBank

    @property
    def vendor(self) -> str:
        """FC43 vendor name."""
        return "Ginlong"

    @property
    def model(self) -> str:
        """FC17 / FC43 model."""
        return self.identity.model_string

    @property
    def revision(self) -> str:
        """FC43 revision."""
        return "1.0"

    def register(self, address: int, now: datetime) -> int:
        """One register as a client reads it."""
        if DISPATCH_FIRST <= address <= DISPATCH_LAST:
            return self.dispatch.register(address, now)
        if address == 34504:
            return self.dispatch.running_status(now)
        return self.registers.get(address, 0)

    def read(self, address: int, count: int) -> list[int]:
        """Serve a read."""
        now = dt_util.utcnow()
        return [self.register(address + offset, now) for offset in range(count)]

    def write(self, address: int, values: list[int], peer: str) -> str:
        """Serve a write from an allowed peer."""
        now = dt_util.utcnow()
        end = address + len(values) - 1
        statuses: list[str] = []
        outside = [
            address + offset
            for offset in range(len(values))
            if not DISPATCH_FIRST <= address + offset <= DISPATCH_LAST
        ]
        if outside:
            kind = (
                "read registers"
                if all(is_read_register(reg) for reg in outside)
                else "unknown registers"
            )
            _LOGGER.info(
                "Ignored write from %s to %s %s-%s: %s",
                peer,
                kind,
                outside[0],
                outside[-1],
                words(values),
            )
            statuses.append("ignored")
        if end >= DISPATCH_FIRST and address <= DISPATCH_LAST:
            statuses.extend(self._write_dispatch(address, values, peer, now))
        if "invalid" in statuses:
            return "invalid" if "ok" not in statuses else "partly_invalid"
        return "ok" if "ok" in statuses else statuses[0]

    def _write_dispatch(
        self, address: int, values: list[int], peer: str, now: datetime
    ) -> list[str]:
        outcomes = self.dispatch.write(address, values, now)
        for outcome in outcomes:
            if outcome.status is WriteStatus.OK:
                _LOGGER.info(
                    "Tibber %s: %s = %s (%s)",
                    peer,
                    outcome.address,
                    words(outcome.values),
                    outcome.meaning,
                )
            else:
                _LOGGER.warning(
                    "Tibber %s: out of range %s = %s (%s); stored, not used",
                    peer,
                    outcome.address,
                    words(outcome.values),
                    outcome.meaning,
                )
        self._schedule_failsafe(now)
        self._async_notify(TOPIC_DISPATCH)
        return [str(outcome.status) for outcome in outcomes]

    # --- failsafe

    def _schedule_failsafe(self, now: datetime) -> None:
        if self._failsafe_timer is not None:
            self._failsafe_timer()
            self._failsafe_timer = None
        active = self.dispatch.is_active(now)
        if active and not self._was_active:
            _LOGGER.info(
                "Remote dispatch active (failsafe %s min)",
                self.dispatch.failsafe_minutes,
            )
        elif not active and self._was_active:
            _LOGGER.info("Remote dispatch switched off")
        self._was_active = active
        expires = self.dispatch.expires_at()
        if active and expires is not None:
            self._failsafe_timer = async_call_later(
                self.hass,
                expires - now + timedelta(milliseconds=10),
                self._async_failsafe,
            )

    @callback
    def _async_failsafe(self, now: datetime) -> None:
        self._failsafe_timer = None
        if not self.dispatch.is_active(now) and self._was_active:
            self._was_active = False
            _LOGGER.warning(
                "Remote dispatch failsafe expired: no command for %s min",
                self.dispatch.failsafe_minutes,
            )
            self._async_notify(TOPIC_DISPATCH)

    # --- for entities

    def is_active(self) -> bool:
        """Whether Tibber's command currently counts."""
        return self.dispatch.is_active(dt_util.utcnow())

    def effective_power(self) -> EffectivePower:
        """What Home Assistant should give the battery."""
        return self.dispatch.effective_power(self.measurements, dt_util.utcnow())

    def bridge_connected(self) -> bool:
        """Whether an allowed writer has a connection open."""
        return self.server.is_connected(self.settings.writers)

    def snapshot(self) -> dict[str, Any]:
        """Every emulated register, for the diagnostics."""
        now = dt_util.utcnow()
        addresses = sorted(
            {*self.registers, 34504, *range(DISPATCH_FIRST, DISPATCH_LAST + 1)}
        )
        return {str(a): self.register(a, now) for a in addresses}
