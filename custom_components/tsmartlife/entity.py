"""Common device registration for TSmartLife entities."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import Coordinator
from .const import CONF_APPLIANCE, CONF_MODEL, DOMAIN
from .status import ACTUAL, DOORS, FEATURES, MODES, SETTINGS, valid_value
from .telemetry import FLAGS, PREFIX, SCALARS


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


def lan_entity(appliance, key):
    if key in DOORS + FEATURES:
        domain = "binary_sensor"
    elif key in MODES:
        domain = "switch"
    else:
        domain = "sensor"
    return f"{domain}.{appliance}_{key}"


def live_reading(coordinator, key):
    """Allow valid zero and off states. Never retain a prior cloud sample on failure."""
    if coordinator.last_update_success and coordinator.data:
        live = coordinator.data.live
        if key in live.values:
            return live.values[key], "tsmartlife_cloud", live.sources[key]
    if not coordinator.lan_fallback or key.startswith(PREFIX):
        return None, None, None
    source = lan_entity(coordinator.appliance_id, key)
    state = coordinator.hass.states.get(source)
    if state is None or state.attributes.get("restored"):
        return None, None, None
    value = valid_value(key, state.state, state.attributes.get("unit_of_measurement"))
    if value is None:
        return None, None, None
    return value, source, "midea_ac_lan"


class LiveEntity(RefrigeratorEntity):
    """Cloud first, with an optional local HA state for each missing field."""

    def __init__(self, entry, key):
        super().__init__(entry, key)
        self.key = key

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        if self.coordinator.lan_fallback and not self.key.startswith(PREFIX):
            self.async_on_remove(
                async_track_state_change_event(
                    self.hass,
                    [lan_entity(self.coordinator.appliance_id, self.key)],
                    self._lan_changed,
                )
            )

    @callback
    def _lan_changed(self, event):
        if (
            not self.coordinator.last_update_success
            or self.key not in self.coordinator.data.live.values
        ):
            self.async_write_ha_state()

    @property
    def available(self):
        return live_reading(self.coordinator, self.key)[0] is not None

    @property
    def extra_state_attributes(self):
        _, source, method = live_reading(self.coordinator, self.key)
        attrs = {"data_source": source, "status_method": method}
        if self.key in ACTUAL + SETTINGS:
            attrs["temperature_source"] = source
        return attrs


def watch_telemetry(entry, add, entity_cls, binary=False):
    """Discover optional telemetry on startup and on later valid status changes."""
    coord = entry.runtime_data
    seen = set()
    allowed = FLAGS if binary else SCALARS

    @callback
    def detect():
        if not coord.last_update_success or not coord.data:
            return
        new = [
            k
            for k in sorted(coord.data.live.values)
            if k not in seen
            and k.startswith(PREFIX)
            and k.removeprefix(PREFIX) in allowed
        ]
        if new:
            seen.update(new)
            add([entity_cls(entry, k) for k in new])

    detect()
    entry.async_on_unload(coord.async_add_listener(detect))


class TelemetryEntity(LiveEntity):
    """Expose only observed CA fields under Diagnostics. Avoid unit guesses."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry, key):
        super().__init__(entry, key)
        name = key.removeprefix(PREFIX)
        self._attr_translation_key = None
        self._attr_name = "CA · " + name.replace("_", " ").capitalize()
        self._attr_entity_registry_enabled_default = False

    @property
    def extra_state_attributes(self):
        return {
            **super().extra_state_attributes,
            "api_field": self.key.removeprefix(PREFIX),
        }
