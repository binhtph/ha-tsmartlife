"""Common device registration for TSmartLife entities."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import Coordinator
from .const import CONF_APPLIANCE, CONF_MODEL, DOMAIN


class RefrigeratorEntity(CoordinatorEntity[Coordinator]):
    """Separate cloud device so Midea AC LAN can keep its own registry entry."""

    _attr_has_entity_name = True

    def __init__(self, entry: ConfigEntry, key: str):
        super().__init__(entry.runtime_data)
        identifier = str(entry.data[CONF_APPLIANCE])
        self._attr_unique_id = f"{identifier}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, identifier)},
            name=f"TSmartLife {entry.data[CONF_MODEL]} · {identifier[-4:]}",
            manufacturer="Toshiba",
            model=entry.data[CONF_MODEL],
        )
