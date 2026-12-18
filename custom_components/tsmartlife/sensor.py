"""Refrigerator readings and cloud response status."""

import math
from typing import ClassVar

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import (
    EntityCategory,
    UnitOfEnergy,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import callback
from homeassistant.helpers.event import async_track_state_change_event

from .const import CONF_APPLIANCE, CONF_MODEL, CONF_REPORT, PERIODS, REPORT_STATES
from .entity import RefrigeratorEntity
from .report import REPORT_TYPES


async def async_setup_entry(hass, entry, async_add_entities):
    entities = [
        Reading(entry, f"{zone}_actual_temp")
        for zone in ("refrigerator", "flex_zone", "freezer")
    ]
    entities.append(ReportStatus(entry, "report_status"))
    if entry.data[CONF_REPORT]:
        entities.extend(Reading(entry, f"energy_{period}") for period in PERIODS)
        entities.append(Reading(entry, "door_open_count_today"))
        entities.append(Reading(entry, "door_open_duration_today"))
        if entry.data[CONF_MODEL] in REPORT_TYPES:
            entities.extend(
                Reading(entry, key)
                for key in (
                    "energy_last_week",
                    "door_open_count_week",
                    "door_open_duration_week",
                )
            )
    async_add_entities(entities)


class Reading(RefrigeratorEntity, SensorEntity):
    """Expose values only while the latest refresh contains the metric."""

    def __init__(self, entry, key: str):
        super().__init__(entry, key)
        self.key = key
        self.lan_id = None
        if key.startswith("energy_"):
            self._attr_device_class = SensorDeviceClass.ENERGY
            self._attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
            if key != "energy_last_week":
                self._attr_state_class = SensorStateClass.TOTAL_INCREASING
        elif key.endswith("_temp"):
            self.lan_id = f"sensor.{entry.data[CONF_APPLIANCE]}_{key}"
            self._attr_device_class = SensorDeviceClass.TEMPERATURE
            self._attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
            self._attr_state_class = SensorStateClass.MEASUREMENT
        elif key.startswith("door_open_duration_"):
            self._attr_device_class = SensorDeviceClass.DURATION
            self._attr_native_unit_of_measurement = UnitOfTime.SECONDS
        elif key == "door_open_count_week":
            self._attr_icon = "mdi:door-open"

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        if self.lan_id:
            self.async_on_remove(
                async_track_state_change_event(
                    self.hass, [self.lan_id], self._lan_changed
                )
            )

    @callback
    def _lan_changed(self, event):
        self.async_write_ha_state()

    def _temperature(self):
        if self.coordinator.last_update_success:
            value = self.coordinator.data.temperatures.get(self.key)
            if value is not None:
                return value, "tsmartlife_cloud"
        state = self.hass.states.get(self.lan_id)
        if state is None or state.attributes.get("restored"):
            return None, None
        try:
            value = float(state.state)
        except (ValueError, TypeError):
            return None, None
        unit = state.attributes.get("unit_of_measurement")
        if unit == "°F":
            value = (value - 32) / 1.8
        elif unit != "°C":
            return None, None
        if not math.isfinite(value) or not -40 <= value <= 50:
            return None, None
        return value, self.lan_id

    @property
    def extra_state_attributes(self):
        if self.lan_id:
            return {"temperature_source": self._temperature()[1]}
        return None

    @property
    def available(self):
        if self.lan_id:
            return self.native_value is not None
        return super().available and self.native_value is not None

    @property
    def native_value(self):
        if self.lan_id:
            return self._temperature()[0]
        return self.coordinator.data.report.values.get(self.key)


class ReportStatus(RefrigeratorEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options: ClassVar[list[str]] = list(REPORT_STATES)
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self):
        return self.coordinator.data.report.status

    @property
    def extra_state_attributes(self):
        snapshot = self.coordinator.data
        return {
            "report_code": snapshot.report.code,
            "report_type": self.coordinator.client.report_type_trial,
            "weekly_divisor": self.coordinator.client.week_divisor or None,
            "door_time_unit": self.coordinator.client.door_unit,
            "extended_reports": self.coordinator.client.extended,
            **{
                f"{name}_report_status": detail.status
                for name, detail in snapshot.report.extras.items()
            },
            **{
                f"{name}_report_code": detail.code
                for name, detail in snapshot.report.extras.items()
            },
            **snapshot.report.week_raw,
            "received_fields": sorted(snapshot.report.values),
            "temperature_query": snapshot.query_status,
            "temperature_code": snapshot.query_code,
        }
