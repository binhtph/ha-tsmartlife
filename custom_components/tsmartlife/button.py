"""On-demand inspection of the plugin for the selected refrigerator."""

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .entity import RefrigeratorEntity
from .plugin import analyze


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([InspectPlugin(entry, "inspect_plugin")])


class InspectPlugin(RefrigeratorEntity, ButtonEntity):
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:file-search-outline"

    @property
    def extra_state_attributes(self):
        return {"analysis_status": self.coordinator.plugin_analysis["status"]}

    async def async_press(self):
        coordinator = self.coordinator
        if coordinator.plugin_analysis["status"] == "running":
            return
        coordinator.plugin_analysis = {"status": "running"}
        self.async_write_ha_state()
        try:
            coordinator.plugin_analysis = await analyze(
                coordinator.client,
                coordinator.appliance_id,
                async_get_clientsession(self.hass),
                self.hass.async_add_executor_job,
            )
        finally:
            if coordinator.plugin_analysis["status"] == "running":
                coordinator.plugin_analysis = {"status": "analysis_failed"}
            self.async_write_ha_state()
