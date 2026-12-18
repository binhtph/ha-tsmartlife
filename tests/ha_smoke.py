"""Load the component in a temporary HA instance with mocked cloud I/O."""

import asyncio
import shutil
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

from homeassistant import bootstrap, loader
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry
from midealan.cloud import MideaCloud


async def run(config_dir: str) -> None:
    hass = HomeAssistant(config_dir)
    loader.async_setup(hass)
    hass.config.skip_pip = True
    assert await bootstrap.async_from_config_dict({}, hass)
    await hass.async_start()
    try:
        cloud = Mock(spec=MideaCloud)
        cloud.login_with_backoff.return_value = True
        cloud.list_appliances.return_value = {
            1234: {"type": 202, "online": True, "model": "310A0792"}
        }
        cloud.send_transparent.return_value = None
        cloud.last_api_code = 1306
        cloud.request_signed_proxy.return_value = {
            "code": 0,
            "data": {"yearKwh": 123.4},
        }
        flow = hass.config_entries.flow
        start = await flow.async_init("tsmartlife", context={"source": "user"})
        assert start["step_id"] == "user"
        with patch("custom_components.tsmartlife.get_midea_cloud", return_value=cloud):
            pick = await flow.async_configure(
                start["flow_id"],
                {"username": "sample@example.invalid", "password": "fake"},
            )
            assert pick["step_id"] == "device"
            done = await flow.async_configure(
                pick["flow_id"], {"appliance_id": "1234", "energy_report": True}
            )
            await hass.async_block_till_done()
            entry = done["result"]
            assert entry.state == ConfigEntryState.LOADED, entry.state
            registry = entity_registry.async_get(hass)
            button = registry.async_get_entity_id(
                "button", "tsmartlife", "1234_inspect_plugin"
            )
            assert button
            with patch(
                "custom_components.tsmartlife.button.analyze",
                return_value={"status": "no_matches"},
            ):
                await hass.services.async_call(
                    "button", "press", {"entity_id": button}, blocking=True
                )
            assert entry.runtime_data.plugin_analysis["status"] == "no_matches"
            energy = registry.async_get_entity_id(
                "sensor", "tsmartlife", "1234_energy_year"
            )
            assert energy and hass.states.get(energy).state == "123.4"
            temp = registry.async_get_entity_id(
                "sensor", "tsmartlife", "1234_freezer_actual_temp"
            )
            assert hass.states.get(temp).state == "unavailable"
            source = "sensor.1234_freezer_actual_temp"
            hass.states.async_set(source, "-20", {"unit_of_measurement": "°C"})
            await hass.async_block_till_done()
            assert float(hass.states.get(temp).state) == -20
            assert hass.states.get(temp).attributes["temperature_source"] == source
            hass.states.async_remove(source)
            await hass.async_block_till_done()
            assert hass.states.get(temp).state == "unavailable"
            cloud.request_signed_proxy.return_value = {
                "code": 10001,
                "msg": "Missing parameter type PRIVATE",
                "data": None,
            }
            await entry.runtime_data.async_refresh()
            await hass.async_block_till_done()
            assert hass.states.get(energy).state == "unavailable"
            snapshot = entry.runtime_data.data
            assert snapshot.query_code == 1306
            assert snapshot.report.status == "rejected"
            assert snapshot.report.code == "10001"
            from custom_components.tsmartlife.diagnostics import (
                async_get_config_entry_diagnostics,
            )

            diag = await async_get_config_entry_diagnostics(hass, entry)
            assert diag["report_type_trial"] == "week"
            assert diag["report_error_hints"] == ["parameter", "missing", "type"]
            assert diag["received_fields"] == []
            assert "PRIVATE" not in str(diag)
            await entry.runtime_data.async_refresh()
            assert cloud.request_signed_proxy.await_count == 2
            assert await hass.config_entries.async_unload(entry.entry_id)
    finally:
        await hass.async_stop()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root:
        shutil.copytree(
            Path(__file__).resolve().parents[1] / "custom_components",
            Path(root) / "custom_components",
        )
        asyncio.run(run(root))
