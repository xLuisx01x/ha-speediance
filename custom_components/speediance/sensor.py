"""Sensoren für Speediance."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import UnitOfEnergy, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_WEIGHT_UNIT, DOMAIN, UNIT_KG
from .coordinator import SpeedianceCoordinator, SpeedianceData


@dataclass(frozen=True, kw_only=True)
class SpeedianceSensorDescription(SensorEntityDescription):
    value_fn: Callable[[SpeedianceData], Any]
    attrs_fn: Callable[[SpeedianceData], dict[str, Any]] | None = None


def _last_attrs(d: SpeedianceData) -> dict[str, Any]:
    return d.last.as_dict() if d.last else {}


def _history_attrs(d: SpeedianceData) -> dict[str, Any]:
    return {"stats": d.stats, "workouts": [w.as_dict() for w in d.workouts]}


SENSORS: tuple[SpeedianceSensorDescription, ...] = (
    SpeedianceSensorDescription(
        key="last_workout",
        translation_key="last_workout",
        icon="mdi:dumbbell",
        value_fn=lambda d: d.last.title if d.last else None,
        attrs_fn=_last_attrs,
    ),
    SpeedianceSensorDescription(
        key="last_workout_time",
        translation_key="last_workout_time",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda d: d.last.start if d.last else None,
    ),
    SpeedianceSensorDescription(
        key="days_since_last",
        translation_key="days_since_last",
        icon="mdi:calendar-clock",
        native_unit_of_measurement=UnitOfTime.DAYS,
        value_fn=lambda d: d.stats.get("days_since_last"),
    ),
    SpeedianceSensorDescription(
        key="sessions_this_week",
        translation_key="sessions_this_week",
        icon="mdi:counter",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: d.stats.get("sessions_this_week"),
    ),
    SpeedianceSensorDescription(
        key="volume_7d",
        translation_key="volume_7d",
        icon="mdi:weight",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: d.stats.get("volume_7d"),
    ),
    SpeedianceSensorDescription(
        key="minutes_7d",
        translation_key="minutes_7d",
        native_unit_of_measurement=UnitOfTime.MINUTES,
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: d.stats.get("minutes_7d"),
    ),
    SpeedianceSensorDescription(
        key="calories_7d",
        translation_key="calories_7d",
        icon="mdi:fire",
        native_unit_of_measurement="kcal",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: d.stats.get("calories_7d"),
    ),
    SpeedianceSensorDescription(
        key="history",
        translation_key="history",
        icon="mdi:history",
        value_fn=lambda d: d.stats.get("sessions_28d"),
        attrs_fn=_history_attrs,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: SpeedianceCoordinator = entry.runtime_data
    async_add_entities(SpeedianceSensor(coordinator, desc) for desc in SENSORS)


class SpeedianceSensor(CoordinatorEntity[SpeedianceCoordinator], SensorEntity):
    _attr_has_entity_name = True
    # Verlauf-Liste nicht in die Datenbank schreiben (zu groß).
    _unrecorded_attributes = frozenset({"workouts", "stats"})

    def __init__(
        self, coordinator: SpeedianceCoordinator, desc: SpeedianceSensorDescription
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = desc
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.unique_id}_{desc.key}"
        if desc.key == "volume_7d":
            self._attr_native_unit_of_measurement = entry.data.get(
                CONF_WEIGHT_UNIT, UNIT_KG
            )
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.unique_id)},
            name="Speediance Gym Monster",
            manufacturer="Speediance",
            model="Gym Monster",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def native_value(self) -> Any:
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        fn = self.entity_description.attrs_fn
        return fn(self.coordinator.data) if fn else None
