"""Sign in locally through the Home Assistant UI and select an owned fridge."""

from typing import Any

import probatio as vol
from homeassistant import config_entries
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers import selector

from . import make_client
from .client import Client, CloudUnavailable, Fridge, LoginError
from .const import CONF_APPLIANCE, CONF_MODEL, CONF_REPORT, CONF_WEEK_DIVISOR, DOMAIN
from .report import REPORT_TYPES, match_week_divisor

LOGIN_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_USERNAME): selector.TextSelector(),
        vol.Required(vol.Secret(CONF_PASSWORD)): selector.TextSelector(
            selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
        ),
    }
)


class TSmartLifeFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Store only the credentials and configuration for the selected device."""

    VERSION = 1
    _credentials: dict[str, str]
    _client: Client
    _devices: dict[int, Fridge]

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry):
        return WeeklyOptionsFlow()

    def _handoff(self, unique_id: str) -> None:
        """Avoid a second login during setup. Discard unclaimed clients."""
        pending = self.hass.data.setdefault(DOMAIN, {})
        client = self._client
        pending[unique_id] = client

        def expire():
            if pending.get(unique_id) is client:
                pending.pop(unique_id)

        self.hass.loop.call_later(60, expire)

    async def async_step_user(self, user_input: dict[str, Any] | None = None):
        errors = {}
        if user_input is not None:
            self._credentials = {
                CONF_USERNAME: user_input[CONF_USERNAME].strip(),
                CONF_PASSWORD: user_input[CONF_PASSWORD],
            }
            self._client = make_client(self.hass, self._credentials)
            try:
                self._devices = await self._client.discover()
            except LoginError:
                errors["base"] = "invalid_auth"
            except CloudUnavailable:
                errors["base"] = "cannot_connect"
            else:
                if self.source == config_entries.SOURCE_REAUTH:
                    entry = self._get_reauth_entry()
                    if entry.data[CONF_APPLIANCE] not in self._devices:
                        errors["base"] = "wrong_account"
                    else:
                        self._handoff(entry.unique_id)
                        return self.async_update_reload_and_abort(
                            entry, data_updates=self._credentials
                        )
                elif self._devices:
                    return await self.async_step_device()
                else:
                    errors["base"] = "no_devices"
        return self.async_show_form(
            step_id="user", data_schema=LOGIN_SCHEMA, errors=errors
        )

    async def async_step_device(self, user_input: dict[str, Any] | None = None):
        if user_input is not None:
            fridge = self._devices[int(user_input[CONF_APPLIANCE])]
            unique_id = str(fridge.appliance_id)
            await self.async_set_unique_id(unique_id)
            self._abort_if_unique_id_configured()
            self._handoff(unique_id)
            return self.async_create_entry(
                title=f"{fridge.name} ({fridge.model})",
                data={
                    **self._credentials,
                    CONF_APPLIANCE: fridge.appliance_id,
                    CONF_MODEL: fridge.model,
                    CONF_REPORT: user_input[CONF_REPORT],
                },
            )
        choices = [
            {
                "value": str(key),
                "label": f"{item.name} ({item.model}, …{str(key)[-4:]})",
            }
            for key, item in self._devices.items()
        ]
        return self.async_show_form(
            step_id="device",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_APPLIANCE): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=choices, mode=selector.SelectSelectorMode.DROPDOWN
                        )
                    ),
                    vol.Required(CONF_REPORT, default=True): bool,
                }
            ),
        )

    async def async_step_reauth(self, entry_data):
        return await self.async_step_user()


class WeeklyOptionsFlow(config_entries.OptionsFlowWithReload):
    """Use an app reading once, without retaining it in Home Assistant options."""

    async def async_step_init(self, user_input=None):
        entry = self.config_entry
        if not entry.data[CONF_REPORT] or REPORT_TYPES.get(entry.data[CONF_MODEL]) != 1:
            return self.async_abort(reason="no_week_report")
        options = dict(entry.options)
        if user_input and user_input.get("clear_week"):
            options.pop(CONF_WEEK_DIVISOR, None)
            return self.async_create_entry(data=options)
        coordinator = getattr(entry, "runtime_data", None)
        raw = {}
        if coordinator and coordinator.last_update_success and coordinator.data:
            raw = coordinator.data.report.week_raw
        errors = {}
        if user_input is not None:
            divisor = match_week_divisor(
                raw.get("this_week_statistics"), user_input.get("app_week_kwh")
            )
            if divisor is not None:
                options[CONF_WEEK_DIVISOR] = divisor
                return self.async_create_entry(data=options)
            errors["app_week_kwh"] = "week_mismatch"
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Optional("app_week_kwh"): selector.TextSelector(),
                    vol.Optional("clear_week", default=False): bool,
                }
            ),
            description_placeholders={
                "current": str(raw.get("this_week_statistics", "—")),
                "previous": str(raw.get("last_week_statistics", "—")),
                "divisor": str(options.get(CONF_WEEK_DIVISOR, "—")),
            },
            errors=errors,
        )
