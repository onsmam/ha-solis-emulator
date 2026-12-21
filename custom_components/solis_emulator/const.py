"""Constants for the Solis Modbus Emulator."""

from typing import Final

DOMAIN: Final = "solis_emulator"
DEFAULT_NAME: Final = "Solis Emulator"
ENTITY_PREFIX: Final = "solis_emulator"

# --- network
CONF_PORT: Final = "port"
CONF_ALLOWED_WRITERS: Final = "allowed_writers"
CONF_ALLOWED_READERS: Final = "allowed_readers"
CONF_UNIT_IDS: Final = "unit_ids"

# --- identity
CONF_MODEL_CODE: Final = "model_code"
CONF_MODEL_STRING: Final = "model_string"
CONF_SERIAL: Final = "serial_number"
CONF_DISPATCH_VERSION: Final = "dispatch_version"

# --- behaviour
CONF_NOMINAL_POWER: Final = "nominal_power"
CONF_NOMINAL_BATTERY_VOLTAGE: Final = "nominal_battery_voltage"
CONF_STALE_TIMEOUT: Final = "stale_timeout"
CONF_BATTERY_POWER_SIGNED: Final = "battery_power_signed"

# --- sources (one section per source)
CONF_SOURCES: Final = "sources"
CONF_ENTITY: Final = "entity"
CONF_FACTOR: Final = "factor"
CONF_INVERT: Final = "invert"

DEFAULT_PORT: Final = 502
DEFAULT_ALLOWED_WRITERS: Final = ["192.168.1.161"]
# Solis S6 single-phase LV hybrid (3-18 kW), per the Solis register document.
DEFAULT_MODEL_CODE: Final = "0x2090"
DEFAULT_MODEL_STRING: Final = "Solis S6-EH1P"
# Synthetic: not the serial number of a real Solis inverter.
DEFAULT_SERIAL: Final = "S2WLSTEMU000001"
DEFAULT_DISPATCH_VERSION: Final = 1
DEFAULT_NOMINAL_POWER: Final = 3680
DEFAULT_NOMINAL_BATTERY_VOLTAGE: Final = 38.4
DEFAULT_STALE_TIMEOUT: Final = 30

# Model codes offered in the config flow; any other value can be typed.
MODEL_CODE_PRESETS: Final = ["0x2090", "0x2091", "0x2030", "2030"]
MODEL_STRING_PRESETS: Final = ["Solis S6-EH1P", "Solis S6-EH3P"]

# Source keys. Internal conventions, after factor and invert:
#   grid_power     W, + import / - export
#   pv_power       W, >= 0
#   battery_power     W, + discharge / - charge, at the battery (DC)
#   battery_ac_power  W, + discharge / - charge, at the AC side
SOURCE_GRID_POWER: Final = "grid_power"
SOURCE_PV_POWER: Final = "pv_power"
SOURCE_BATTERY_POWER: Final = "battery_power"
SOURCE_BATTERY_AC_POWER: Final = "battery_ac_power"
SOURCE_SOC: Final = "battery_soc"
SOURCE_SOH: Final = "battery_soh"
SOURCE_BATTERY_VOLTAGE: Final = "battery_voltage"
SOURCE_BATTERY_CURRENT: Final = "battery_current"
SOURCE_BATTERY_TEMPERATURE: Final = "battery_temperature"
SOURCE_CHARGE_SOC_LIMIT: Final = "charge_soc_limit"
SOURCE_DISCHARGE_SOC_LIMIT: Final = "discharge_soc_limit"
SOURCE_CAPACITY: Final = "capacity"
SOURCE_MAX_CHARGE_POWER: Final = "max_charge_power"
SOURCE_MAX_DISCHARGE_POWER: Final = "max_discharge_power"

SOURCES: Final = (
    SOURCE_GRID_POWER,
    SOURCE_PV_POWER,
    SOURCE_BATTERY_POWER,
    SOURCE_BATTERY_AC_POWER,
    SOURCE_SOC,
    SOURCE_SOH,
    SOURCE_BATTERY_VOLTAGE,
    SOURCE_BATTERY_CURRENT,
    SOURCE_BATTERY_TEMPERATURE,
    SOURCE_CHARGE_SOC_LIMIT,
    SOURCE_DISCHARGE_SOC_LIMIT,
    SOURCE_CAPACITY,
    SOURCE_MAX_CHARGE_POWER,
    SOURCE_MAX_DISCHARGE_POWER,
)

# Entity ids the config flow suggests when they exist: the ones the
# alphaess_modbus_vitapower integration creates in a Dutch installation,
# and SolarEdge's AC power.
SUGGESTED_SOURCE_ENTITIES: Final = {
    SOURCE_PV_POWER: "sensor.solaredge_ac_power",
    SOURCE_BATTERY_POWER: "sensor.vitapower_batterijvermogen",
    SOURCE_BATTERY_AC_POWER: "sensor.vitapower_ac_vermogen",
    SOURCE_SOC: "sensor.vitapower_soc",
    SOURCE_SOH: "sensor.vitapower_gezondheid_soh",
    SOURCE_BATTERY_VOLTAGE: "sensor.vitapower_batterijspanning",
    SOURCE_BATTERY_CURRENT: "sensor.vitapower_batterijstroom",
    SOURCE_BATTERY_TEMPERATURE: "sensor.vitapower_hoogste_celtemperatuur",
    SOURCE_CHARGE_SOC_LIMIT: "sensor.vitapower_laadgrens_soc",
    SOURCE_DISCHARGE_SOC_LIMIT: "sensor.vitapower_ontlaadgrens_soc",
    SOURCE_CAPACITY: "sensor.vitapower_capaciteit",
    SOURCE_MAX_CHARGE_POWER: "sensor.vitapower_maximaal_laadvermogen",
    SOURCE_MAX_DISCHARGE_POWER: "sensor.vitapower_maximaal_ontlaadvermogen",
}

# How many requests the diagnostics keep, and how many read ranges the
# "last register range" sensor lists.
REQUEST_LOG_SIZE: Final = 200
TOP_RANGES: Final = 20
