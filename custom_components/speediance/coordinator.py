"""Daten-Koordinator: holt regelmäßig die Trainingsliste und berechnet Kennzahlen."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import SpeedianceAuthError, SpeedianceClient, SpeedianceError, Workout
from .const import (
    CONF_HISTORY_DAYS,
    CONF_SCAN_MINUTES,
    DEFAULT_HISTORY_DAYS,
    DEFAULT_SCAN_MINUTES,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)


@dataclass
class SpeedianceData:
    workouts: list[Workout] = field(default_factory=list)
    last: Workout | None = None
    stats: dict[str, Any] = field(default_factory=dict)


def _window(workouts: list[Workout], start: datetime) -> list[Workout]:
    return [w for w in workouts if w.start and w.start >= start]


def compute_stats(workouts: list[Workout]) -> dict[str, Any]:
    now = dt_util.now()
    week_start = (now - timedelta(days=now.weekday())).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    last7 = _window(workouts, now - timedelta(days=7))
    last28 = _window(workouts, now - timedelta(days=28))
    this_week = _window(workouts, week_start)
    last = workouts[0] if workouts else None
    days_since = (now.date() - last.start.date()).days if last and last.start else None
    return {
        "sessions_this_week": len(this_week),
        "sessions_7d": len(last7),
        "sessions_28d": len(last28),
        "avg_sessions_per_week_28d": round(len(last28) / 4, 1),
        "volume_7d": round(sum(w.volume for w in last7), 1),
        "volume_28d": round(sum(w.volume for w in last28), 1),
        "minutes_7d": round(sum(w.duration_sec for w in last7) / 60),
        "calories_7d": sum(w.calories for w in last7),
        "days_since_last": days_since,
    }


class SpeedianceCoordinator(DataUpdateCoordinator[SpeedianceData]):
    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, client: SpeedianceClient
    ) -> None:
        minutes = entry.options.get(CONF_SCAN_MINUTES, DEFAULT_SCAN_MINUTES)
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(minutes=minutes),
        )
        self.client = client

    @property
    def history_days(self) -> int:
        return self.config_entry.options.get(CONF_HISTORY_DAYS, DEFAULT_HISTORY_DAYS)

    async def _async_update_data(self) -> SpeedianceData:
        try:
            workouts = await self.client.fetch_workouts(self.history_days)
        except SpeedianceAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except SpeedianceError as err:
            raise UpdateFailed(str(err)) from err
        return SpeedianceData(
            workouts=workouts,
            last=workouts[0] if workouts else None,
            stats=compute_stats(workouts),
        )
