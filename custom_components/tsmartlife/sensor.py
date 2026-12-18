"""Refrigerator readings and cloud response status."""

from typing import ClassVar

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import (
    EntityCategory,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfTemperature,
    UnitOfTime,
)

from .const import CONF_MODEL, CONF_REPORT, PERIODS, REPORT_MORE, REPORT_STATES
from .entity import (
    LiveEntity,
    RefrigeratorEntity,
    TelemetryEntity,
    live_reading,
    watch_telemetry,
)
from .report import REPORT_TYPES
from .status import ACTUAL, CORE, EXTRA, SETTINGS


async def async_setup_entry(hass, entry, async_add_entities):
    entities = [LiveSensor(entry, key) for key in ACTUAL]
    if entry.data[CONF_MODEL] == "310A0792":
        entities.extend(LiveSensor(entry, key) for key in SETTINGS + EXTRA)
        entities.append(CloudStatus(entry, "cloud_status"))
        watch_telemetry(entry, async_add_entities, OptionalSensor)
    entities.append(ReportStatus(entry, "report_status"))
    if entry.data[CONF_REPORT]:
        if entry.data[CONF_MODEL] == "310A0792":
            entities.append(CloudAveragePower(entry, "average_power"))
        entities.extend(Reading(entry, f"energy_{period}") for period in PERIODS)
        entities.append(Reading(entry, "door_open_count_today"))
        entities.append(Reading(entry, "door_open_duration_today"))
        if entry.data[CONF_MODEL] in REPORT_TYPES:
            entities.extend(
                Reading(entry, key)
                for key in (
                    "energy_last_week",
                    *REPORT_MORE,
                    "door_open_count_week",
                    "door_open_duration_week",
                )
            )
    async_add_entities(entities)


class CloudAveragePower(RefrigeratorEntity, SensorEntity):
    """Report-derived mean, independent of live status and LAN entities."""

    _attr_device_class = SensorDeviceClass.POWER
    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 2

    @property
    def suggested_object_id(self):
        return "average_power"

    @property
    def available(self):
        return super().available and self.coordinator.average_power is not None

    @property
    def native_value(self):
        reading = self.coordinator.average_power
        return reading.watts if reading is not None else None

    @property
    def extra_state_attributes(self):
        attrs = {
            "data_source": "tsmartlife_cloud",
            "measurement_method": "average_from_kwh",
        }
        if self.coordinator.last_update_success and (reading := self.coordinator.average_power):
            attrs.update(
                basis=reading.basis,
                window_hours=reading.hours,
                energy_kwh=reading.energy_kwh,
                sampled_at=reading.sampled_at.isoformat(),
            )
        return attrs


class OptionalSensor(TelemetryEntity, SensorEntity):
    @property
    def native_value(self):
        return live_reading(self.coordinator, self.key)[0]


class LiveSensor(LiveEntity, SensorEntity):
    def __init__(self, entry, key):
        super().__init__(entry, key)
        if key in ACTUAL + SETTINGS:
            self._attr_device_class = SensorDeviceClass.TEMPERATURE
            self._attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
            self._attr_state_class = SensorStateClass.MEASUREMENT
        else:
            self._attr_entity_registry_enabled_default = False

    @property
    def native_value(self):
        return live_reading(self.coordinator, self.key)[0]


class CloudStatus(RefrigeratorEntity, SensorEntity):
    """Assess the nine core fields independently of LAN availability."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options: ClassVar[list[str]] = ["complete", "partial", "no_data", "offline"]
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self):
        snap = self.coordinator.data
        if not snap.online:
            return "offline"
        if CORE <= snap.live.values.keys():
            return "complete"
        return "partial" if snap.live.values else "no_data"

    @property
    def extra_state_attributes(self):
        live = self.coordinator.data.live
        return {
            "cloud_fields": sorted(live.values),
            "missing_core_fields": sorted(CORE - live.values.keys()),
            "cloud_queries": live.queries,
            "lan_fallback": self.coordinator.lan_fallback,
        }


class Reading(RefrigeratorEntity, SensorEntity):
    """Expose values only while the latest refresh contains the metric."""

    def __init__(self, entry, key: str):
        super().__init__(entry, key)
        self.key = key
        if key.startswith("energy_"):
            self._attr_device_class = SensorDeviceClass.ENERGY
            self._attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
            if key in ("energy_today", "energy_week", "energy_month", "energy_year"):
                self._attr_state_class = SensorStateClass.TOTAL_INCREASING
        elif key.startswith("door_open_duration_"):
            self._attr_device_class = SensorDeviceClass.DURATION
            self._attr_native_unit_of_measurement = UnitOfTime.SECONDS
        elif key.startswith("raw_door_time_"):
            self._attr_entity_category = EntityCategory.DIAGNOSTIC
            self._attr_entity_registry_enabled_default = False
        elif key.startswith("door_open_count_"):
            self._attr_icon = "mdi:door-open"

    @property
    def extra_state_attributes(self):
        attrs = {"data_source": "tsmartlife_cloud"}
        if self.key.startswith("energy_"):
            attrs["measurement_method"] = "unknown"
            year = self.coordinator.data.report.extras.get("year")
            if (
                self.key == "energy_year"
                and year
                and year.records.get("status") == "validated"
            ):
                attrs["aggregation"] = "sum_of_months"
        return attrs

    @property
    def available(self):
        return super().available and self.native_value is not None

    @property
    def native_value(self):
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
