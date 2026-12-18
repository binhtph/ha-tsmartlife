"""Toshiba TSmartLife cloud integration."""

import logging
import time
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util
from midealan.cloud import get_midea_cloud

from .client import Client, CloudUnavailable, LoginError, Snapshot
from .const import (
    CONF_APPLIANCE,
    CONF_DOOR_UNIT,
    CONF_EXTENDED,
    CONF_LAN,
    CONF_MODEL,
    CONF_REPORT,
    CONF_STATUS_POLL,
    CONF_WEEK_DIVISOR,
    DEFAULT_STATUS_POLL,
    DEFAULT_WEEK_DIVISOR,
    DOMAIN,
)
from .power import AveragePower, average_power
from .status import poll_seconds

PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.BUTTON]
_LOGGER = logging.getLogger(__name__)


def make_client(hass: HomeAssistant, credentials) -> Client:
    """Use HA's shared HTTP session and the dedicated overseas cloud."""
    return Client(
        get_midea_cloud(
            "TSmartLife",
            async_get_clientsession(hass),
            credentials[CONF_USERNAME],
            credentials[CONF_PASSWORD],
        )
    )


class Coordinator(DataUpdateCoordinator[Snapshot]):
    """Poll live status independently of the slower energy report schedule."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: Client):
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            config_entry=entry,
            update_interval=timedelta(minutes=30),
        )
        self.client = client
        self.client.week_divisor = entry.options.get(
            CONF_WEEK_DIVISOR, DEFAULT_WEEK_DIVISOR
        )
        self.client.door_unit = entry.options.get(CONF_DOOR_UNIT)
        self.client.extended = entry.options.get(CONF_EXTENDED, True)
        self.lan_fallback = entry.options.get(CONF_LAN, False)
        self._target = entry.data[CONF_MODEL] == "310A0792"
        self.status_poll = entry.options.get(CONF_STATUS_POLL, DEFAULT_STATUS_POLL)
        self.plugin_analysis = {"status": "not_requested"}
        self.appliance_id = entry.data[CONF_APPLIANCE]
        self.enable_report = entry.data[CONF_REPORT]
        self._report_day = None
        self._next_report = 0.0
        self.average_power: AveragePower | None = None

    async def _async_update_data(self) -> Snapshot:
        try:
            sampled_at = dt_util.now()
            today = sampled_at.date()
            previous = None
            if (
                self.data
                and self.last_update_success
                and self._report_day == today
                and time.monotonic() < self._next_report
            ):
                previous = self.data.report
            snapshot = await self.client.read(
                self.appliance_id,
                self.enable_report,
                today=today,
                previous_report=previous,
            )
            if previous is None:
                self._next_report = time.monotonic() + 30 * 60
                self._report_day = today
                # Do not extend the averaging interval when reusing cached kWh.
                if self._target and self.enable_report:
                    self.average_power = average_power(snapshot.report.values, sampled_at)
            self.update_interval = timedelta(
                seconds=poll_seconds(self._target, snapshot.live, self.status_poll)
            )
            return snapshot
        except LoginError:
            raise ConfigEntryAuthFailed("TSmartLife sign-in rejected") from None
        except CloudUnavailable:
            self.update_interval = timedelta(minutes=30)
            raise UpdateFailed(
                "Unable to refresh the selected TSmartLife refrigerator"
            ) from None


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Reuse the authenticated client handed over by the setup flow."""
    client = hass.data.get(DOMAIN, {}).pop(entry.unique_id, None)
    coordinator = Coordinator(hass, entry, client or make_client(hass, entry.data))
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
