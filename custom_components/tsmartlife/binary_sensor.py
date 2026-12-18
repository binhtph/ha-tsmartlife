"""Cloud-reported connection state."""

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory

from .const import CONF_MODEL
from .entity import (
    LiveEntity,
    RefrigeratorEntity,
    TelemetryEntity,
    live_reading,
    watch_telemetry,
)
from .status import DOORS, FEATURES, MODES


async def async_setup_entry(hass, entry, async_add_entities):
    entities = [CloudOnline(entry, "online")]
    if entry.data[CONF_MODEL] == "310A0792":
        entities.extend(Indicator(entry, key) for key in DOORS + MODES + FEATURES)
        watch_telemetry(entry, async_add_entities, OptionalFlag, binary=True)
    async_add_entities(entities)


class OptionalFlag(TelemetryEntity, BinarySensorEntity):
    @property
    def is_on(self):
        return live_reading(self.coordinator, self.key)[0]


class Indicator(LiveEntity, BinarySensorEntity):
    """Read-only door and mode indications. These entities never send SET."""

    def __init__(self, entry, key):
        super().__init__(entry, key)
        if key in DOORS:
            self._attr_device_class = BinarySensorDeviceClass.DOOR
            if key in ("flex_zone_door", "freezer_door"):
                self._attr_entity_registry_enabled_default = False
        elif key in FEATURES or key in ("smart_mode", "energy_saving_mode"):
            self._attr_entity_registry_enabled_default = False

    @property
    def suggested_object_id(self):
        """Keep the original singular suffix even with the plural display name."""
        if self.key == "refrigerator_door":
            return self.key
        return super().suggested_object_id

    @property
    def is_on(self):
        return live_reading(self.coordinator, self.key)[0]


class CloudOnline(RefrigeratorEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def is_on(self):
        return self.coordinator.data.online
