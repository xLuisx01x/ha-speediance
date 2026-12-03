"""Speediance Gym Monster – inoffizielle Home-Assistant-Integration."""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, Platform
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import SpeedianceClient, SpeedianceError, compact
from .const import (
    CONF_DEVICE_TYPE,
    CONF_REGION,
    CONF_WEIGHT_UNIT,
    DEFAULT_DEVICE_TYPE,
    DOMAIN,
    REGION_GLOBAL,
    SERVICE_CREATE_PROGRAM,
    SERVICE_GET_LIBRARY,
    SERVICE_GET_SESSION,
    SERVICE_GET_WORKOUTS,
    SERVICE_RESERVE_PROGRAM,
    UNIT_KG,
)
from .coordinator import SpeedianceCoordinator

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.SENSOR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

MAX_DETAIL_SESSIONS = 20

SET_SCHEMA = vol.Schema(
    {
        vol.Optional("reps", default=10): vol.All(vol.Coerce(int), vol.Range(min=0, max=200)),
        vol.Optional("weight", default=0): vol.All(vol.Coerce(float), vol.Range(min=0, max=150)),
        vol.Optional("mode", default=1): vol.Coerce(int),
        vol.Optional("rest", default=60): vol.All(vol.Coerce(int), vol.Range(min=0, max=600)),
        vol.Optional("seconds"): vol.All(vol.Coerce(int), vol.Range(min=1, max=600)),
    },
    extra=vol.ALLOW_EXTRA,
)
EXERCISE_SCHEMA = vol.Schema(
    {
        vol.Required("id"): vol.Coerce(int),
        vol.Optional("title", default=""): cv.string,
        vol.Required("sets"): vol.All(cv.ensure_list, [SET_SCHEMA], vol.Length(min=1)),
    },
    extra=vol.ALLOW_EXTRA,
)
ENTRY_FIELD = {vol.Optional("config_entry_id"): cv.string}


def _entry(hass: HomeAssistant, call: ServiceCall) -> ConfigEntry:
    entry_id = call.data.get("config_entry_id")
    entries = [
        e
        for e in hass.config_entries.async_entries(DOMAIN)
        if e.state is ConfigEntryState.LOADED and (not entry_id or e.entry_id == entry_id)
    ]
    if not entries:
        raise ServiceValidationError("Keine geladene Speediance-Integration gefunden")
    return entries[0]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Aktionen (Services) registrieren."""

    async def get_workouts(call: ServiceCall) -> ServiceResponse:
        entry = _entry(hass, call)
        coord: SpeedianceCoordinator = entry.runtime_data
        try:
            workouts = await coord.client.fetch_workouts(call.data["days"])
            result: dict[str, Any] = {
                "weight_unit": entry.data.get(CONF_WEIGHT_UNIT, UNIT_KG),
                "count": len(workouts),
                "workouts": [w.as_dict() for w in workouts],
            }
            if call.data["details"]:
                for wd, w in zip(result["workouts"][:MAX_DETAIL_SESSIONS], workouts):
                    s = await coord.client.fetch_session(w.training_id, w.raw_type)
                    wd["session"] = compact({"info": s["info"], "detail": s["detail"]})
                if len(workouts) > MAX_DETAIL_SESSIONS:
                    result["note"] = (
                        f"Details nur für die letzten {MAX_DETAIL_SESSIONS} Einheiten"
                    )
        except SpeedianceError as err:
            raise HomeAssistantError(str(err)) from err
        return result

    async def get_session(call: ServiceCall) -> ServiceResponse:
        entry = _entry(hass, call)
        coord: SpeedianceCoordinator = entry.runtime_data
        try:
            s = await coord.client.fetch_session(call.data["training_id"])
        except SpeedianceError as err:
            raise HomeAssistantError(str(err)) from err
        return s if call.data["raw"] else compact(s)

    async def get_library(call: ServiceCall) -> ServiceResponse:
        entry = _entry(hass, call)
        coord: SpeedianceCoordinator = entry.runtime_data
        dt = call.data.get(CONF_DEVICE_TYPE) or entry.data.get(
            CONF_DEVICE_TYPE, DEFAULT_DEVICE_TYPE
        )
        try:
            lib = await coord.client.fetch_library(int(dt))
        except SpeedianceError as err:
            raise HomeAssistantError(str(err)) from err
        search = (call.data.get("search") or "").lower()
        muscle = (call.data.get("muscle") or "").lower()
        if search:
            lib = [x for x in lib if search in (x["name"] or "").lower()]
        if muscle:
            lib = [x for x in lib if muscle in (x["muscle"] or "").lower()]
        return {"device_type": int(dt), "count": len(lib), "exercises": lib}

    async def create_program(call: ServiceCall) -> ServiceResponse:
        entry = _entry(hass, call)
        coord: SpeedianceCoordinator = entry.runtime_data
        reserve = call.data.get("date")
        if reserve == "today":
            reserve = date.today().isoformat()
        elif isinstance(reserve, date):
            reserve = reserve.isoformat()
        try:
            result = await coord.client.create_program(
                name=call.data["name"],
                exercises=call.data["exercises"],
                device_type=int(
                    call.data.get(CONF_DEVICE_TYPE)
                    or entry.data.get(CONF_DEVICE_TYPE, DEFAULT_DEVICE_TYPE)
                ),
                weight_unit=entry.data.get(CONF_WEIGHT_UNIT, UNIT_KG),
                reserve_date=reserve,
            )
        except SpeedianceError as err:
            raise HomeAssistantError(str(err)) from err
        return result

    async def reserve_program(call: ServiceCall) -> ServiceResponse:
        entry = _entry(hass, call)
        coord: SpeedianceCoordinator = entry.runtime_data
        dt = int(
            call.data.get(CONF_DEVICE_TYPE)
            or entry.data.get(CONF_DEVICE_TYPE, DEFAULT_DEVICE_TYPE)
        )
        results = {}
        for d in call.data["dates"]:
            day = date.today().isoformat() if d == "today" else (
                d.isoformat() if isinstance(d, date) else str(d))
            try:
                await coord.client.reserve_program(call.data["template_code"], day, dt)
                results[day] = "ok"
            except SpeedianceError as err:
                results[day] = str(err)
        return {"results": results}

    async def api_get(call: ServiceCall) -> ServiceResponse:
        """Diagnose: beliebigen GET-Pfad der Speediance-API abfragen."""
        entry = _entry(hass, call)
        coord: SpeedianceCoordinator = entry.runtime_data
        path = call.data["path"]
        if not path.startswith("/") or "://" in path:
            raise ServiceValidationError("Pfad muss mit / beginnen")
        try:
            env = await coord.client.get(path)
        except SpeedianceError as err:
            return {"error": str(err)}
        return env if call.data["raw"] else compact(env)

    hass.services.async_register(
        DOMAIN,
        "api_get",
        api_get,
        schema=vol.Schema(
            {
                **ENTRY_FIELD,
                vol.Required("path"): cv.string,
                vol.Optional("raw", default=False): cv.boolean,
            }
        ),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_RESERVE_PROGRAM,
        reserve_program,
        schema=vol.Schema(
            {
                **ENTRY_FIELD,
                vol.Required("template_code"): cv.string,
                vol.Required("dates"): vol.All(cv.ensure_list, [vol.Any("today", cv.date, cv.string)]),
                vol.Optional(CONF_DEVICE_TYPE): vol.Coerce(int),
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_WORKOUTS,
        get_workouts,
        schema=vol.Schema(
            {
                **ENTRY_FIELD,
                vol.Optional("days", default=28): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=365)
                ),
                vol.Optional("details", default=False): cv.boolean,
            }
        ),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_SESSION,
        get_session,
        schema=vol.Schema(
            {
                **ENTRY_FIELD,
                vol.Required("training_id"): vol.Coerce(int),
                vol.Optional("raw", default=False): cv.boolean,
            }
        ),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_LIBRARY,
        get_library,
        schema=vol.Schema(
            {
                **ENTRY_FIELD,
                vol.Optional("search"): cv.string,
                vol.Optional("muscle"): cv.string,
                vol.Optional(CONF_DEVICE_TYPE): vol.Coerce(int),
            }
        ),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_CREATE_PROGRAM,
        create_program,
        schema=vol.Schema(
            {
                **ENTRY_FIELD,
                vol.Required("name"): vol.All(cv.string, vol.Length(min=1, max=60)),
                vol.Required("exercises"): vol.All(
                    cv.ensure_list, [EXERCISE_SCHEMA], vol.Length(min=1)
                ),
                vol.Optional("date"): vol.Any("today", cv.date, cv.string),
                vol.Optional(CONF_DEVICE_TYPE): vol.Coerce(int),
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    client = SpeedianceClient(
        async_get_clientsession(hass),
        entry.data[CONF_EMAIL],
        entry.data[CONF_PASSWORD],
        entry.data.get(CONF_REGION, REGION_GLOBAL),
    )
    coordinator = SpeedianceCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_reload))
    return True


async def _reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
