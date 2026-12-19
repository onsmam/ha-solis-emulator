"""Sensors of the Solis Modbus Emulator: Tibber's command and what was reported."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
import time
from typing import Any, override

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfPower, UnitOfTime
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.typing import StateType

from . import SolisEmulatorConfigEntry
from .const import TOP_RANGES
from .dispatch import EffectiveStatus, Mode
from .emulator import (
    TOPIC_DISPATCH,
    TOPIC_MEASUREMENTS,
    TOPIC_READ,
    TOPIC_REFUSED,
    SolisEmulator,
)
from .entity import EmulatorEntity, EmulatorEntityDescription

PARALLEL_UPDATES = 0

# The register-range sensor changes on every read; write it at most this often.
READ_SENSOR_INTERVAL = 10.0


@dataclass(frozen=True, kw_only=True)
class EmulatorSensorDescription(EmulatorEntityDescription, SensorEntityDescription):
    """Describe an emulator sensor."""

    value_fn: Callable[[SolisEmulator], StateType | datetime]
    available_fn: Callable[[SolisEmulator], bool] = lambda _e: True
    attributes_fn: Callable[[SolisEmulator], Mapping[str, Any]] | None = None


def _effective_attributes(emulator: SolisEmulator) -> dict[str, Any]:
    effective = emulator.effective_power()
    return {"status": str(effective.status), "limited_by": list(effective.limited_by)}


def _effective_value(emulator: SolisEmulator) -> int | None:
    effective = emulator.effective_power()
    return effective.watts if effective.status is EffectiveStatus.OK else None


SENSORS: tuple[EmulatorSensorDescription, ...] = (
    EmulatorSensorDescription(
        key="tibber_modus",
        topics=(TOPIC_DISPATCH,),
        device_class=SensorDeviceClass.ENUM,
        options=[str(mode) for mode in Mode],
        value_fn=lambda e: str(e.dispatch.mode),
    ),
    EmulatorSensorDescription(
        key="tibber_vermogen_gevraagd",
        topics=(TOPIC_DISPATCH,),
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT,
        value_fn=lambda e: e.dispatch.requested_power,
    ),
    EmulatorSensorDescription(
        key="tibber_vermogen_effectief",
        topics=(TOPIC_DISPATCH, TOPIC_MEASUREMENTS),
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT,
        value_fn=_effective_value,
        available_fn=lambda e: e.is_active(),
        attributes_fn=_effective_attributes,
    ),
    EmulatorSensorDescription(
        key="soc_ondergrens",
        topics=(TOPIC_DISPATCH,),
        native_unit_of_measurement=PERCENTAGE,
        value_fn=lambda e: e.dispatch.soc_lower,
    ),
    EmulatorSensorDescription(
        key="soc_bovengrens",
        topics=(TOPIC_DISPATCH,),
        native_unit_of_measurement=PERCENTAGE,
        value_fn=lambda e: e.dispatch.soc_upper,
    ),
    EmulatorSensorDescription(
        key="reserve_soc",
        topics=(TOPIC_DISPATCH,),
        native_unit_of_measurement=PERCENTAGE,
        value_fn=lambda e: e.dispatch.reserve_soc,
    ),
    EmulatorSensorDescription(
        key="failsafe_interval",
        topics=(TOPIC_DISPATCH,),
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        value_fn=lambda e: e.dispatch.failsafe_minutes,
    ),
    EmulatorSensorDescription(
        key="laatste_dispatch",
        topics=(TOPIC_DISPATCH,),
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda e: e.dispatch.last_write,
    ),
    EmulatorSensorDescription(
        key="gemeld_huisverbruik",
        topics=(TOPIC_MEASUREMENTS,),
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT,
        value_fn=lambda e: e.registers.get(33147, 0),
    ),
    EmulatorSensorDescription(
        key="gemeld_batterijvermogen",
        topics=(TOPIC_MEASUREMENTS,),
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT,
        value_fn=lambda e: round(e.measurements.solis_battery_power),
    ),
    EmulatorSensorDescription(
        key="geweigerde_schrijfacties",
        topics=(TOPIC_REFUSED,),
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda e: e.log.refused_writes,
    ),
)

LAST_RANGE = EmulatorSensorDescription(
    key="laatste_registerreeks",
    topics=(TOPIC_READ,),
    entity_category=EntityCategory.DIAGNOSTIC,
    value_fn=lambda e: e.log.last_range,
    attributes_fn=lambda e: {
        "top_ranges": e.log.top_ranges(TOP_RANGES),
        "unit_ids": {str(unit): n for unit, n in e.log.unit_ids.items()},
    },
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SolisEmulatorConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the emulator's sensors."""
    emulator = entry.runtime_data
    entities: list[EmulatorSensor] = [
        EmulatorSensor(emulator, description) for description in SENSORS
    ]
    entities.append(ThrottledEmulatorSensor(emulator, LAST_RANGE))
    async_add_entities(entities)


class EmulatorSensor(EmulatorEntity, SensorEntity):
    """A value from the emulator."""

    entity_description: EmulatorSensorDescription

    def __init__(
        self, emulator: SolisEmulator, description: EmulatorSensorDescription
    ) -> None:
        """Initialize the sensor."""
        super().__init__(emulator, description, "sensor")

    @property
    @override
    def available(self) -> bool:
        """Whether the value means something now."""
        return self.entity_description.available_fn(self.emulator)

    @property
    @override
    def native_value(self) -> StateType | datetime:
        """The value."""
        return self.entity_description.value_fn(self.emulator)

    @property
    @override
    def extra_state_attributes(self) -> Mapping[str, Any] | None:
        """Extra detail, if the sensor has any."""
        if self.entity_description.attributes_fn is None:
            return None
        return self.entity_description.attributes_fn(self.emulator)


class ThrottledEmulatorSensor(EmulatorSensor):
    """Writes its state at most every READ_SENSOR_INTERVAL seconds."""

    _unrecorded_attributes = frozenset({"top_ranges", "unit_ids"})

    def __init__(
        self, emulator: SolisEmulator, description: EmulatorSensorDescription
    ) -> None:
        """Initialize the sensor."""
        super().__init__(emulator, description)
        self._last_write = 0.0
        self._pending: CALLBACK_TYPE | None = None

    @override
    async def async_added_to_hass(self) -> None:
        """Follow the emulator, throttled."""
        await super(EmulatorEntity, self).async_added_to_hass()
        self.async_on_remove(
            self.emulator.async_add_listener(
                self.entity_description.topics, self._async_throttled_write
            )
        )
        self.async_on_remove(self._cancel_pending)

    @callback
    def _cancel_pending(self) -> None:
        if self._pending is not None:
            self._pending()
            self._pending = None

    @callback
    def _async_throttled_write(self) -> None:
        if self._pending is not None:
            return
        wait = self._last_write + READ_SENSOR_INTERVAL - time.monotonic()
        if wait <= 0:
            self._write_now()
            return
        self._pending = async_call_later(self.hass, wait, self._async_delayed)

    @callback
    def _async_delayed(self, _now: datetime) -> None:
        self._pending = None
        self._write_now()

    @callback
    def _write_now(self) -> None:
        self._last_write = time.monotonic()
        self.async_write_ha_state()
