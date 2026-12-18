"""Load the component in a temporary HA instance with mocked cloud I/O."""

import asyncio
import shutil
import tempfile
from datetime import UTC, datetime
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
        cloud._make_general_data.return_value = {"appId": "test"}
        cloud._api_request.return_value = None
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
            assert hass.states.get(temp).state == "unavailable"
            assert not entry.runtime_data.lan_fallback
            cloud.last_api_code = 0
            cloud._api_request.return_value = {
                "status": {
                    "freezing_real_temperature": "-18",
                    "refrigeration_real_temperature": "6",
                    "left_variable_real_temperature": "3",
                    "storage_temperature": "7",
                    "freezing_temperature": "-17",
                    "left_flexzone_temperature": "2",
                    "storage_door_state": "off",
                    "flexzone_door_state": "off",
                    "freezer_door_state": "on",
                    "holiday_mode": "off",
                    "fast_cold_minute": "15",
                    "power_consumption_high": 0,
                    "power_consumption_low": 0,
                    "freezing_sensor_error": "no",
                    "accessToken": "NEVER_EXPORT",
                }
            }
            calls = cloud.request_signed_proxy.await_count
            await entry.runtime_data.async_refresh()
            await hass.async_block_till_done()
            assert cloud.request_signed_proxy.await_count == calls
            assert float(hass.states.get(temp).state) == -18
            assert (
                hass.states.get(temp).attributes["temperature_source"]
                == "tsmartlife_cloud"
            )
            assert hass.states.get(temp).attributes["status_method"] == "lua"
            for key, expected in (
                ("refrigerator_door", "off"),
                ("holiday_mode", "off"),
            ):
                eid = registry.async_get_entity_id(
                    "binary_sensor", "tsmartlife", "1234_" + key
                )
                assert hass.states.get(eid).state == expected
            for domain, key in (
                ("binary_sensor", "freezer_door"),
                ("binary_sensor", "flex_zone_door"),
                ("sensor", "ca_power_consumption_high"),
                ("sensor", "ca_power_consumption_low"),
            ):
                eid = registry.async_get_entity_id(domain, "tsmartlife", "1234_" + key)
                assert eid and registry.async_get(eid).disabled_by == "integration", key
                assert hass.states.get(eid) is None
            original_id = registry.async_get_entity_id(
                "binary_sensor", "tsmartlife", "1234_refrigerator_door"
            )
            assert original_id.endswith("_refrigerator_door"), original_id
            assert hass.states.get(original_id).name.endswith("Refrigerator doors")
            assert registry.async_get_entity_id(
                "sensor", "tsmartlife", "1234_ca_fast_cold_minute"
            )
            assert registry.async_get_entity_id(
                "binary_sensor", "tsmartlife", "1234_ca_freezing_sensor_error"
            )
            assert entry.runtime_data.update_interval.total_seconds() == 300
            options = hass.config_entries.options
            form = await options.async_init(entry.entry_id)
            saved = await options.async_configure(
                form["flow_id"], {"status_poll_seconds": "15"}
            )
            await hass.async_block_till_done()
            assert saved["type"] == "create_entry"
            assert entry.runtime_data.update_interval.total_seconds() == 15
            assert not entry.runtime_data.lan_fallback
            door = registry.async_get_entity_id(
                "binary_sensor", "tsmartlife", "1234_refrigerator_door"
            )
            assert door == original_id
            calls = cloud.request_signed_proxy.await_count
            for value in ("on", "off"):
                cloud._api_request.return_value["status"]["storage_door_state"] = value
                await entry.runtime_data.async_refresh()
                assert hass.states.get(door).state == value
                assert hass.states.get(door).attributes["status_method"] == "lua"
            assert cloud.request_signed_proxy.await_count == calls
            hass.states.async_remove(source)
            await hass.async_block_till_done()
            assert float(hass.states.get(temp).state) == -18
            # Use synthetic records with the field layout seen on the 310A0792.
            reports = {
                2: {
                    "code": 0,
                    "data": {
                        "this_month_statistics": 20.5,
                        "dailyRecord": [
                            {"reportDate": f"2026-12-{i:02d}", "statistics": amount}
                            for i, amount in enumerate([12] * 13 + [11] * 4 + [5], 1)
                        ],
                    },
                },
                3: {
                    "code": 0,
                    "data": {
                        "this_month_statistics": 20.5,
                        "yearRecord": [
                            {"reportDate": f"2026-{i:02d}", "statistics": amount}
                            for i, amount in enumerate([35.0] * 10 + [37.3, 20.5], 1)
                        ],
                    },
                },
                1: {
                    "code": 0,
                    "data": {
                        "this_week_statistics": 6.6,
                        "last_week_statistics": 8.7,
                        "this_week_doorOpenCount": 27,
                        "last_week_doorOpenCount": 35,
                        "this_week_doorOpenTime": 120.0,
                        "last_week_doorOpenTime": 276.0,
                    },
                },
            }
            cloud.request_signed_proxy.side_effect = lambda path, payload: reports[
                payload["type"]
            ]
            entry.runtime_data._next_report = 0
            with patch("custom_components.tsmartlife.dt_util") as local_clock:
                local_clock.now.return_value = datetime(2026, 12, 18, 12, tzinfo=UTC)
                await entry.runtime_data.async_refresh()
                sampled = entry.runtime_data.average_power
                local_clock.now.return_value = datetime(2026, 12, 18, 12, 5, tzinfo=UTC)
                await entry.runtime_data.async_refresh()
                assert entry.runtime_data.average_power is sampled
            await hass.async_block_till_done()
            week = registry.async_get_entity_id(
                "sensor", "tsmartlife", "1234_energy_week"
            )
            status = registry.async_get_entity_id(
                "sensor", "tsmartlife", "1234_report_status"
            )

            def reading(key):
                entity_id = registry.async_get_entity_id(
                    "sensor", "tsmartlife", "1234_" + key
                )
                return hass.states.get(entity_id)

            assert float(hass.states.get(week).state) == 6.6
            assert hass.states.get(status).state == "available"
            assert hass.states.get(status).attributes["this_week_statistics"] == 6.6
            assert float(reading("energy_last_week").state) == 8.7
            assert "state_class" not in reading("energy_last_week").attributes
            assert float(reading("energy_month").state) == 20.5
            assert reading("cloud_status").state == "complete"
            assert float(reading("energy_yesterday").state) == 1.1
            assert reading("energy_month").attributes["measurement_method"] == "unknown"
            assert float(reading("energy_year").state) == 407.8
            assert float(reading("energy_today").state) == 0.5
            power = reading("average_power")
            assert power.entity_id.endswith("_average_power")
            assert power.attributes["unit_of_measurement"] == "W"
            assert power.attributes["data_source"] == "tsmartlife_cloud"
            assert power.attributes["window_hours"] == 36
            assert power.attributes["basis"] == "yesterday_and_today"
            assert abs(float(power.state) - 44.444) < 0.01
            assert int(reading("door_open_count_week").state) == 27
            assert reading("door_open_duration_week").state == "unavailable"
            from custom_components.tsmartlife.diagnostics import (
                async_get_config_entry_diagnostics,
            )

            diag = await async_get_config_entry_diagnostics(hass, entry)
            assert diag["field_sources"]["freezer_door"] == "lua"
            assert diag["status_poll_seconds"] == 15
            assert diag["requested_status_poll_seconds"] == 15
            assert "NEVER_EXPORT" not in str(diag)
            assert len(diag["weekly_fields"]) == 6
            assert "407.8" not in str(diag)
            assert diag["period_reports"]["month"]["status"] == "available"
            assert diag["period_reports"]["year"]["code"] == "0"
            for name in ("month", "year"):
                assert diag["period_reports"][name]["records"]["status"] == "validated"
            assert [
                c.args[1]["type"]
                for c in cloud.request_signed_proxy.await_args_list[-3:]
            ] == [1, 2, 3]
            options = hass.config_entries.options
            form = await options.async_init(entry.entry_id)
            assert form["description_placeholders"]["current"] == "6.6"
            bad = await options.async_configure(
                form["flow_id"], {"app_week_kwh": "1.1", "extended_reports": True}
            )
            assert bad["errors"]["app_week_kwh"] == "week_mismatch"
            cloud._api_request.return_value = None
            cloud.last_api_code = 1306
            saved = await options.async_configure(
                form["flow_id"],
                {
                    "app_week_kwh": "6,6",
                    "door_delta_minutes": "2,6",
                    "status_poll_seconds": "300",
                    "extended_reports": False,
                    "lan_fallback": True,
                },
            )
            await hass.async_block_till_done()
            assert saved["type"] == "create_entry"
            assert dict(entry.options) == {
                "weekly_divisor": 1,
                "door_time_unit": "s",
                "extended_reports": False,
                "lan_fallback": True,
            }
            hass.states.async_set(source, "-20", {"unit_of_measurement": "°C"})
            await hass.async_block_till_done()
            assert float(hass.states.get(temp).state) == -20
            assert hass.states.get(temp).attributes["temperature_source"] == source
            cloud._api_request.return_value = {"freezing_real_temperature": "-17"}
            cloud.last_api_code = 0
            await entry.runtime_data.async_refresh()
            assert float(hass.states.get(temp).state) == -17
            cloud._api_request.return_value = None
            cloud.last_api_code = 1306
            await entry.runtime_data.async_refresh()
            assert float(hass.states.get(temp).state) == -20
            assert float(hass.states.get(week).state) == 6.6
            assert float(reading("door_open_duration_week").state) == 120.0
            assert reading("energy_month").state == "unavailable"
            assert reading("average_power").attributes["basis"] == "last_week"
            assert hass.states.get(week).attributes["unit_of_measurement"] == "kWh"
            assert hass.states.get(status).state == "available"
            form = await options.async_init(entry.entry_id)
            await options.async_configure(
                form["flow_id"],
                {
                    "clear_week": True,
                    "clear_door": True,
                    "extended_reports": True,
                    "lan_fallback": False,
                },
            )
            await hass.async_block_till_done()
            assert "weekly_divisor" not in entry.options
            assert hass.states.get(temp).state == "unavailable"
            assert float(hass.states.get(week).state) == 6.6
            assert reading("door_open_duration_week").state == "unavailable"
            cloud.request_signed_proxy.side_effect = None
            calls = cloud.request_signed_proxy.await_count
            cloud.request_signed_proxy.return_value = {
                "code": 10004,
                "msg": "Unsupported type PRIVATE",
                "data": None,
            }
            entry.runtime_data._next_report = 0
            await entry.runtime_data.async_refresh()
            await hass.async_block_till_done()
            assert hass.states.get(energy).state == "unavailable"
            snapshot = entry.runtime_data.data
            assert snapshot.query_code == 1306
            assert snapshot.report.status == "rejected"
            assert reading("average_power").state == "unavailable"
            assert snapshot.report.code == "10004"

            diag = await async_get_config_entry_diagnostics(hass, entry)
            assert diag["report_type_trial"] == 1
            assert diag["report_error_hints"] == ["unsupported", "type"]
            assert diag["received_fields"] == []
            assert "PRIVATE" not in str(diag)
            await entry.runtime_data.async_refresh()
            assert cloud.request_signed_proxy.await_count == calls + 1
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
