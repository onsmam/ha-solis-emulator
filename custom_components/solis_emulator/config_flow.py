"""Config and options flow for the Solis Modbus Emulator."""

import asyncio
from collections.abc import Mapping
import errno
import ipaddress
from typing import Any, override

import probatio

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
)

from .codec import parse_model_code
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
    DEFAULT_ALLOWED_WRITERS,
    DEFAULT_DISPATCH_VERSION,
    DEFAULT_MODEL_CODE,
    DEFAULT_MODEL_STRING,
    DEFAULT_NAME,
    DEFAULT_NOMINAL_BATTERY_VOLTAGE,
    DEFAULT_NOMINAL_POWER,
    DEFAULT_PORT,
    DEFAULT_SERIAL,
    DEFAULT_STALE_TIMEOUT,
    DOMAIN,
    MODEL_CODE_PRESETS,
    MODEL_STRING_PRESETS,
    SOURCES,
    SUGGESTED_SOURCE_ENTITIES,
)

DEFAULT_SETTINGS: dict[str, Any] = {
    CONF_PORT: DEFAULT_PORT,
    CONF_ALLOWED_WRITERS: DEFAULT_ALLOWED_WRITERS,
    CONF_ALLOWED_READERS: [],
    CONF_UNIT_IDS: [],
    CONF_MODEL_CODE: DEFAULT_MODEL_CODE,
    CONF_MODEL_STRING: DEFAULT_MODEL_STRING,
    CONF_SERIAL: DEFAULT_SERIAL,
    CONF_NOMINAL_POWER: DEFAULT_NOMINAL_POWER,
    CONF_NOMINAL_BATTERY_VOLTAGE: DEFAULT_NOMINAL_BATTERY_VOLTAGE,
    CONF_STALE_TIMEOUT: DEFAULT_STALE_TIMEOUT,
    CONF_BATTERY_POWER_SIGNED: False,
    CONF_DISPATCH_VERSION: DEFAULT_DISPATCH_VERSION,
}


def _box(minimum: float, maximum: float, step: float | str = 1) -> NumberSelector:
    return NumberSelector(
        NumberSelectorConfig(
            mode=NumberSelectorMode.BOX, min=minimum, max=maximum, step=step
        )
    )


SETTINGS_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_PORT): probatio.All(
            _box(1, 65535), probatio.Coerce(int)
        ),
        probatio.Optional(CONF_ALLOWED_WRITERS): TextSelector(
            TextSelectorConfig(multiple=True)
        ),
        probatio.Optional(CONF_ALLOWED_READERS): TextSelector(
            TextSelectorConfig(multiple=True)
        ),
        probatio.Optional(CONF_UNIT_IDS): TextSelector(
            TextSelectorConfig(multiple=True)
        ),
        probatio.Required(CONF_MODEL_CODE): SelectSelector(
            SelectSelectorConfig(
                options=MODEL_CODE_PRESETS,
                custom_value=True,
                mode=SelectSelectorMode.DROPDOWN,
            )
        ),
        probatio.Required(CONF_MODEL_STRING): SelectSelector(
            SelectSelectorConfig(
                options=MODEL_STRING_PRESETS,
                custom_value=True,
                mode=SelectSelectorMode.DROPDOWN,
            )
        ),
        probatio.Required(CONF_SERIAL): TextSelector(),
        probatio.Required(CONF_NOMINAL_POWER): probatio.All(
            _box(100, 30000), probatio.Coerce(int)
        ),
        probatio.Required(CONF_NOMINAL_BATTERY_VOLTAGE): probatio.All(
            _box(1, 1000, 0.1), probatio.Coerce(float)
        ),
        probatio.Required(CONF_STALE_TIMEOUT): probatio.All(
            _box(5, 3600), probatio.Coerce(int)
        ),
        probatio.Required(CONF_BATTERY_POWER_SIGNED): BooleanSelector(),
        probatio.Required(CONF_DISPATCH_VERSION): probatio.All(
            _box(1, 3), probatio.Coerce(int)
        ),
    }
)


def _source_schema() -> probatio.Schema:
    return probatio.Schema(
        {
            probatio.Optional(CONF_ENTITY): EntitySelector(
                EntitySelectorConfig(domain=["sensor", "number", "input_number"])
            ),
            probatio.Required(CONF_FACTOR, default=1.0): probatio.All(
                _box(-1_000_000, 1_000_000, "any"), probatio.Coerce(float)
            ),
            probatio.Required(CONF_INVERT, default=False): BooleanSelector(),
        }
    )


SOURCES_SCHEMA = probatio.Schema(
    {
        probatio.Required(key): section(_source_schema(), {"collapsed": False})
        for key in SOURCES
    }
)


def _default_sources(hass: HomeAssistant) -> dict[str, dict[str, Any]]:
    """Prefill the sources that exist under their usual entity id."""
    sources: dict[str, dict[str, Any]] = {}
    for key in SOURCES:
        sources[key] = {CONF_FACTOR: 1.0, CONF_INVERT: False}
        entity_id = SUGGESTED_SOURCE_ENTITIES.get(key)
        if entity_id and hass.states.get(entity_id) is not None:
            sources[key][CONF_ENTITY] = entity_id
    return sources


def _parse_unit_ids(items: list[Any]) -> list[int] | None:
    """Unit ids as numbers 0-255, or None if one is not."""
    units: list[int] = []
    for item in items:
        text = str(item).strip()
        if not text:
            continue
        if not text.isdigit() or not 0 <= int(text) <= 255:
            return None
        units.append(int(text))
    return units


def _validate_settings(data: dict[str, Any]) -> dict[str, str]:
    """Field errors in the general settings."""
    errors: dict[str, str] = {}
    for key in (CONF_ALLOWED_WRITERS, CONF_ALLOWED_READERS):
        try:
            data[key] = [
                str(ipaddress.ip_address(item.strip()))
                for item in data.get(key) or []
                if item.strip()
            ]
        except ValueError:
            errors[key] = "invalid_ip"
    units = _parse_unit_ids(data.get(CONF_UNIT_IDS) or [])
    if units is None:
        errors[CONF_UNIT_IDS] = "invalid_unit_id"
    else:
        data[CONF_UNIT_IDS] = units
    try:
        parse_model_code(data[CONF_MODEL_CODE])
    except ValueError:
        errors[CONF_MODEL_CODE] = "invalid_model_code"
    serial = data.get(CONF_SERIAL, "")
    if not serial.isascii() or len(serial) > 32:
        errors[CONF_SERIAL] = "invalid_serial"
    return errors


async def _async_test_port(port: int) -> str | None:
    """Try to bind the port; return an error key if that fails."""
    try:
        server = await asyncio.start_server(
            lambda _r, w: w.close(), port=port, reuse_address=True
        )
    except OSError as err:
        return "port_in_use" if err.errno == errno.EADDRINUSE else "cannot_listen"
    server.close()
    await server.wait_closed()
    return None


def _clean_sources(user_input: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Keep each source's section, dropping an empty entity field."""
    sources: dict[str, dict[str, Any]] = {}
    for key in SOURCES:
        section_data = dict(user_input.get(key) or {})
        if not section_data.get(CONF_ENTITY):
            section_data.pop(CONF_ENTITY, None)
        sources[key] = section_data
    return sources


class SettingsSteps:
    """The two steps the config and the options flow share."""

    hass: HomeAssistant
    _settings: dict[str, Any]

    async def _async_settings_errors(
        self, user_input: dict[str, Any], running_port: int | None
    ) -> dict[str, str]:
        errors = _validate_settings(user_input)
        if user_input[CONF_PORT] != running_port and (
            error := await _async_test_port(user_input[CONF_PORT])
        ):
            errors[CONF_PORT] = error
        return errors


class SolisEmulatorConfigFlow(SettingsSteps, ConfigFlow, domain=DOMAIN):
    """Set the emulator up."""

    VERSION = 1

    def __init__(self) -> None:
        """Start with the defaults."""
        self._settings = dict(DEFAULT_SETTINGS)

    @staticmethod
    @callback
    @override
    def async_get_options_flow(config_entry: ConfigEntry) -> SolisEmulatorOptionsFlow:
        """Everything can be changed afterwards."""
        return SolisEmulatorOptionsFlow()

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Network and identity."""
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = await self._async_settings_errors(user_input, None)
            if not errors:
                self._settings.update(user_input)
                return await self.async_step_sources()
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                SETTINGS_SCHEMA, user_input or self._settings
            ),
            errors=errors,
        )

    async def async_step_sources(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Which entities feed the registers."""
        if user_input is not None:
            return self.async_create_entry(
                title=DEFAULT_NAME,
                data={},
                options={**self._settings, CONF_SOURCES: _clean_sources(user_input)},
            )
        return self.async_show_form(
            step_id="sources",
            data_schema=self.add_suggested_values_to_schema(
                SOURCES_SCHEMA, _default_sources(self.hass)
            ),
        )


class SolisEmulatorOptionsFlow(SettingsSteps, OptionsFlowWithReload):
    """Change the emulator's settings; the entry reloads afterwards."""

    def __init__(self) -> None:
        """Nothing yet; the entry is known once the flow starts."""
        self._settings = {}

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Network and identity."""
        current = {**DEFAULT_SETTINGS, **self.config_entry.options}
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = await self._async_settings_errors(
                user_input, current.get(CONF_PORT)
            )
            if not errors:
                self._settings = user_input
                return await self.async_step_sources()
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                SETTINGS_SCHEMA, user_input or current
            ),
            errors=errors,
        )

    async def async_step_sources(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Which entities feed the registers."""
        if user_input is not None:
            return self.async_create_entry(
                data={**self._settings, CONF_SOURCES: _clean_sources(user_input)}
            )
        current = self.config_entry.options.get(CONF_SOURCES) or _default_sources(
            self.hass
        )
        return self.async_show_form(
            step_id="sources",
            data_schema=self.add_suggested_values_to_schema(SOURCES_SCHEMA, current),
        )
