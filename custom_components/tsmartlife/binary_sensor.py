"""Cloud-reported connection state."""

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory

from .entity import RefrigeratorEntity


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([CloudOnline(entry, "online")])


class CloudOnline(RefrigeratorEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def is_on(self):
        return self.coordinator.data.online
