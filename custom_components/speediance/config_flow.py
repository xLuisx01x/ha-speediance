"""Einrichtung über die Oberfläche."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import SpeedianceAuthError, SpeedianceClient, SpeedianceError
from .const import (
    CONF_DEVICE_TYPE,
    CONF_HISTORY_DAYS,
    CONF_REGION,
    CONF_SCAN_MINUTES,
    CONF_WEIGHT_UNIT,
    DEFAULT_DEVICE_TYPE,
    DEFAULT_HISTORY_DAYS,
    DEFAULT_SCAN_MINUTES,
    DOMAIN,
    REGION_AUTO,
    REGION_EU,
    REGION_GLOBAL,
    UNIT_KG,
    UNIT_LBS,
)


async def _try_login(hass, email: str, password: str, region: str) -> str:
    """Login testen; bei Auto zuerst EU, dann Global. Gibt die Region zurück."""
    session = async_get_clientsession(hass)
    regions = [REGION_EU, REGION_GLOBAL] if region == REGION_AUTO else [region]
    last_err: Exception | None = None
    for reg in regions:
        client = SpeedianceClient(session, email, password, reg)
        try:
            await client.login()
            return reg
        except SpeedianceAuthError as err:
            last_err = err
    raise last_err or SpeedianceAuthError("Login fehlgeschlagen")


def _user_schema(defaults: Mapping[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_EMAIL, default=defaults.get(CONF_EMAIL, "")): TextSelector(
                TextSelectorConfig(type=TextSelectorType.EMAIL)
            ),
            vol.Required(CONF_PASSWORD): TextSelector(
                TextSelectorConfig(type=TextSelectorType.PASSWORD)
            ),
            vol.Required(
                CONF_REGION, default=defaults.get(CONF_REGION, REGION_AUTO)
            ): SelectSelector(
                SelectSelectorConfig(options=[REGION_AUTO, REGION_EU, REGION_GLOBAL])
            ),
            vol.Required(
                CONF_DEVICE_TYPE,
                default=defaults.get(CONF_DEVICE_TYPE, DEFAULT_DEVICE_TYPE),
            ): NumberSelector(
                NumberSelectorConfig(min=1, max=20, step=1, mode=NumberSelectorMode.BOX)
            ),
            vol.Required(
                CONF_WEIGHT_UNIT, default=defaults.get(CONF_WEIGHT_UNIT, UNIT_KG)
            ): SelectSelector(SelectSelectorConfig(options=[UNIT_KG, UNIT_LBS])),
        }
    )


class SpeedianceConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            email = user_input[CONF_EMAIL].strip().lower()
            await self.async_set_unique_id(email)
            self._abort_if_unique_id_configured()
            try:
                region = await _try_login(
                    self.hass, email, user_input[CONF_PASSWORD], user_input[CONF_REGION]
                )
            except SpeedianceAuthError:
                errors["base"] = "invalid_auth"
            except SpeedianceError:
                errors["base"] = "cannot_connect"
            else:
                data = {
                    **user_input,
                    CONF_EMAIL: email,
                    CONF_REGION: region,
                    CONF_DEVICE_TYPE: int(user_input[CONF_DEVICE_TYPE]),
                }
                return self.async_create_entry(title=f"Speediance ({email})", data=data)
        return self.async_show_form(
            step_id="user", data_schema=_user_schema(user_input or {}), errors=errors
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                region = await _try_login(
                    self.hass,
                    entry.data[CONF_EMAIL],
                    user_input[CONF_PASSWORD],
                    entry.data.get(CONF_REGION, REGION_AUTO),
                )
            except SpeedianceAuthError:
                errors["base"] = "invalid_auth"
            except SpeedianceError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates={
                        CONF_PASSWORD: user_input[CONF_PASSWORD],
                        CONF_REGION: region,
                    },
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_PASSWORD): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    )
                }
            ),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return SpeedianceOptionsFlow()


class SpeedianceOptionsFlow(OptionsFlow):
    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self.config_entry
        if user_input is not None:
            # Gerätetyp und Einheit liegen in data – dort aktualisieren.
            self.hass.config_entries.async_update_entry(
                entry,
                data={
                    **entry.data,
                    CONF_DEVICE_TYPE: int(user_input.pop(CONF_DEVICE_TYPE)),
                    CONF_WEIGHT_UNIT: user_input.pop(CONF_WEIGHT_UNIT),
                },
            )
            return self.async_create_entry(
                data={k: int(v) for k, v in user_input.items()}
            )
        o = entry.options
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_DEVICE_TYPE,
                    default=entry.data.get(CONF_DEVICE_TYPE, DEFAULT_DEVICE_TYPE),
                ): NumberSelector(
                    NumberSelectorConfig(min=1, max=20, step=1, mode=NumberSelectorMode.BOX)
                ),
                vol.Required(
                    CONF_WEIGHT_UNIT, default=entry.data.get(CONF_WEIGHT_UNIT, UNIT_KG)
                ): SelectSelector(SelectSelectorConfig(options=[UNIT_KG, UNIT_LBS])),
                vol.Required(
                    CONF_HISTORY_DAYS,
                    default=o.get(CONF_HISTORY_DAYS, DEFAULT_HISTORY_DAYS),
                ): NumberSelector(
                    NumberSelectorConfig(min=7, max=180, step=1, mode=NumberSelectorMode.BOX)
                ),
                vol.Required(
                    CONF_SCAN_MINUTES,
                    default=o.get(CONF_SCAN_MINUTES, DEFAULT_SCAN_MINUTES),
                ): NumberSelector(
                    NumberSelectorConfig(min=5, max=360, step=5, mode=NumberSelectorMode.BOX)
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
