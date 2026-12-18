"""Cloud and packet tests. No appliance credentials or network required."""

import asyncio
import io
import json
import sys
import unittest
import zipfile
from datetime import UTC, date, datetime
from pathlib import Path
from types import ModuleType
from unittest.mock import AsyncMock, Mock

from midealan.cloud import MideaCloud, get_midea_cloud

# Run these pure client tests without importing Home Assistant's platform code.
COMPONENT = Path(__file__).resolve().parents[1] / "custom_components" / "tsmartlife"
package = ModuleType("tsmartlife_client_test")
package.__path__ = [str(COMPONENT)]
sys.modules[package.__name__] = package
from tsmartlife_client_test.client import (
    Client,
    CloudUnavailable,
    LoginError,
    temperatures,
)
from tsmartlife_client_test.plugin import analyze, inspect_plugin
from tsmartlife_client_test.power import average_power
from tsmartlife_client_test.report import (
    match_door_unit,
    match_week_divisor,
    parse_report,
)
from tsmartlife_client_test.status import (
    CORE,
    DOORS,
    Status,
    parse_ca,
    parse_lua,
    poll_seconds,
    valid_value,
)


class CloudWatts(unittest.TestCase):
    now = datetime(2026, 12, 18, 12, tzinfo=UTC)

    def test_daily_records_only(self):
        values = {"energy_yesterday": 1.1, "energy_today": 0.5, "energy_last_week": 8.7}
        sample = average_power(values, self.now)
        self.assertEqual((sample.watts, sample.hours), (44.444, 36))
        self.assertEqual(sample.basis, "yesterday_and_today")
        self.assertEqual(sample.sampled_at, self.now)

    def test_midnight_and_missing_today(self):
        values = {"energy_yesterday": 1.2, "energy_today": 0}
        self.assertEqual(average_power(values, self.now.replace(hour=0)).watts, 50)
        del values["energy_today"]
        self.assertEqual(average_power(values, self.now).watts, 50)

    def test_first_day_fallback(self):
        sample = average_power({"energy_today": 0, "energy_last_week": 8.7}, self.now)
        self.assertEqual((sample.basis, sample.watts), ("last_week", 51.786))

    def test_unknown_is_not_zero(self):
        for bad in ({}, {"energy_today": 0.5}, {"energy_last_week": -1},
                    {"energy_yesterday": float("nan")}, {"energy_last_week": 1e308}):
            self.assertIsNone(average_power(bad, self.now))
        self.assertEqual(average_power({"energy_yesterday": 0}, self.now).watts, 0)


class DoorPolling(unittest.TestCase):
    def test_only_complete_lua_can_poll_faster(self):
        live = Status()
        self.assertEqual(poll_seconds(True, live, "15"), 1800)
        live.add("lua", {key: False for key in DOORS}, {})
        self.assertEqual(poll_seconds(True, live, "15"), 300)
        live.add("transparent", {key: 1 for key in CORE}, {})
        self.assertEqual(poll_seconds(True, live, "15"), 300)
        live = Status()
        live.add("lua", {key: 0 for key in CORE}, {})
        for value in ("15", "30", "60", "120", "300"):
            self.assertEqual(poll_seconds(True, live, value), int(value))
        self.assertEqual(poll_seconds(False, live, "15"), 1800)
        self.assertEqual(poll_seconds(True, live, "1"), 300)

    def test_only_one_open_door_per_sample(self):
        for index, key in enumerate(("storage", "flexzone", "freezer")):
            sample = {
                name + "_door_state": "on" if name == key else "off"
                for name in ("storage", "flexzone", "freezer")
            }
            values, _ = parse_lua({"status": sample}, 123)
            self.assertEqual([k for k in DOORS if values[k]], [DOORS[index]])


class PluginTest(unittest.IsolatedAsyncioTestCase):
    def test_status_symbols_are_not_active_measurements(self):
        content = io.BytesIO()
        with zipfile.ZipFile(content, "w") as archive:
            archive.writestr(
                "fields.js",
                'luaQuery({storage_door_state:"on", private_token:"NEVER_EXPORT"})',
            )
        result = inspect_plugin(content.getvalue())
        self.assertEqual(result["status_symbols"], ["luaQuery", "storage_door_state"])
        self.assertNotIn("NEVER_EXPORT", str(result))

    async def test_analysis(self):
        content = io.BytesIO()
        with zipfile.ZipFile(content, "w") as archive:
            archive.writestr(
                "plugin.js",
                'fetch("/v1/api/energyReport",{applianceId:123456789,token:"secret",unit:"kWh"})',
            )
        client = Mock(spec=Client)
        client.discover = AsyncMock(return_value={1: Mock(model="310A0792")})
        client.cloud = Mock()
        client.cloud._make_general_data.return_value = {}
        client.cloud._api_request = AsyncMock(
            return_value={"result": [{"url": "https://cdn.msmartlife.net/plugin.zip"}]}
        )
        session = Mock()

        async def chunks(size):
            yield content.getvalue()

        response = Mock(status=200, content_length=len(content.getvalue()))
        response.content.iter_chunked = chunks
        session.get.return_value = AsyncMock()
        session.get.return_value.__aenter__.return_value = response
        result = await analyze(client, 1, session, asyncio.to_thread)
        self.assertEqual(result["status"], "candidates")
        self.assertEqual(result["paths"][0]["path"], "/v1/api/energyReport")
        self.assertIn("applianceId", result["paths"][0]["nearby_parameters"])
        self.assertNotIn("secret", json.dumps(result))
        self.assertNotIn("123456789", json.dumps(result))
        self.assertEqual(
            client.cloud._api_request.await_args.kwargs["data"]["applianceList"][0][
                "appModel"
            ],
            "310A0792",
        )
        self.assertFalse(session.get.call_args.kwargs["allow_redirects"])
        for link, reason in (
            ("https://appsmb.com.example.org/file", "domain"),
            ("https://msmartlife.net.example.org/file", "domain"),
            ("https://fakemsmartlife.net/file", "domain"),
            ("http://cdn.msmartlife.net/file", "scheme"),
            ("https://cdn.msmartlife.net:8443/file", "port"),
            ("https://user@cdn.msmartlife.net/file", "userinfo"),
        ):
            with self.subTest(link=link):
                client.cloud._api_request.return_value = {"result": [{"url": link}]}
                result = await analyze(client, 1, session, asyncio.to_thread)
                self.assertEqual(result["status"], "untrusted_download")
                self.assertEqual(result["reason"], reason)
        session.get.assert_called_once()
        response.status = 302
        client.cloud._api_request.return_value = {
            "result": [{"url": "https://cdn.appsmb.com/file"}]
        }
        result = await analyze(client, 1, session, asyncio.to_thread)
        self.assertEqual(result, {"status": "download_failed", "http_status": 302})
        self.assertEqual(session.get.call_count, 2)
        self.assertFalse(session.get.call_args.kwargs["allow_redirects"])

    def test_report_reference_separate_from_url(self):
        content = io.BytesIO()
        with zipfile.ZipFile(content, "w") as archive:
            archive.writestr(
                "routes.js", 'const api="/bx/v1/api/plugin/getEnergyStatisticsRep"'
            )
            archive.writestr(
                "screen.js",
                'getEnergyStatInfo({applianceCode:123456789,"statType":2,reportDate:"today",energyToken:"secret"})',
            )
        result = inspect_plugin(content.getvalue())
        self.assertEqual(
            result["paths"][0]["path"], "/bx/v1/api/plugin/getEnergyStatisticsRep"
        )
        self.assertEqual(
            result["report_references"],
            [
                {
                    "symbol": "getEnergyStatInfo",
                    "nearby_keys": ["applianceCode", "reportDate", "statType"],
                }
            ],
        )
        self.assertNotIn("secret", json.dumps(result))
        self.assertNotIn("123456789", json.dumps(result))

    def test_report_objects_separate_and_redacted(self):
        content = io.BytesIO()
        with zipfile.ZipFile(content, "w") as archive:
            archive.writestr(
                "report.js",
                "const t={week:1,month:2,year:3};"
                'const other={dateFormat:"yyyy-MM-dd",type:"PRIVATE"};'
                '(0,e.getEnergyStatInfo)({applianceId:"123456789",type:"week",token:"SECRET",startDate:x,deviceSecret:"HIDDEN"});',
            )
        result = inspect_plugin(content.getvalue())
        objects = result["report_objects"]
        direct = [obj["fields"] for obj in objects if obj["relation"] == "argument"]
        self.assertEqual(
            direct,
            [
                {
                    "applianceId": "string",
                    "type": "string:week",
                    "startDate": "expression",
                }
            ],
        )
        self.assertTrue(any(obj["fields"].get("week") == "number:1" for obj in objects))
        self.assertTrue(
            any(obj["fields"].get("dateFormat") == "mask:yyyy-MM-dd" for obj in objects)
        )
        for secret in ("PRIVATE", "123456789", "SECRET", "HIDDEN"):
            self.assertNotIn(secret, json.dumps(result))

    def test_object_passed_by_name(self):
        content = io.BytesIO()
        with zipfile.ZipFile(content, "w") as archive:
            archive.writestr(
                "report.js", "var a={applianceId:x,type:t};d.getEnergyStatInfo(a);"
            )
        objects = inspect_plugin(content.getvalue())["report_objects"]
        self.assertEqual(
            objects,
            [
                {
                    "symbol": "getEnergyStatInfo",
                    "relation": "variable_candidate",
                    "fields": {"applianceId": "expression", "type": "expression"},
                }
            ],
        )

    def test_dynamic_period_expressions(self):
        content = io.BytesIO()
        with zipfile.ZipFile(content, "w") as archive:
            archive.writestr(
                "ui.js",
                "function getEnergyStatInfo(t){var secretIndex=this.state.tabIndex+1;"
                "var a={applianceId:123456789,type:secretIndex,week:(new Date).getDay()};"
                "return d.getEnergyStatInfo(a)}"
                "if(2===secretIndex)this.getEnergyStatInfo(1);",
            )
            archive.writestr(
                "page.js", 'getEnergyStatInfo("W");getEnergyStatInfo("PRIVATE");'
            )
        result = inspect_plugin(content.getvalue())
        hint = result["report_expressions"][0]
        self.assertEqual(hint["relation"], "variable_candidate")
        self.assertEqual(
            hint["fields"], {"type": "v0", "week": "( new Date ) . getDay ( )"}
        )
        self.assertIn("v0 = this . state . tabIndex + 1", hint["possible_bindings"])
        self.assertIn("2 === v0", hint["nearby_comparisons"])
        self.assertEqual(
            {item["first_argument"] for item in result["report_calls"]}, {"1", '"W"'}
        )
        for secret in ("123456789", "secretIndex", "PRIVATE"):
            self.assertNotIn(secret, json.dumps(result))

    def test_period_arrays_calls_and_redaction(self):
        content = io.BytesIO()
        with zipfile.ZipFile(content, "w") as archive:
            archive.writestr(
                "report.js",
                'var unknown="NEVER_SHARE";'
                'getEnergyStatInfo({applianceId:x,type:["W","M","Y"][n],'
                'week:unknown?f(0,1):123456789,day:"PRIVATE"});',
            )
        result = inspect_plugin(content.getvalue())
        hint = result["report_expressions"][0]
        self.assertEqual(hint["relation"], "argument")
        self.assertEqual(hint["fields"]["type"], '[ "W" , "M" , "Y" ] [ v0 ]')
        self.assertIn("( 0 , 1 )", hint["fields"]["week"])
        self.assertIn("v1 = <string>", hint["possible_bindings"])
        for secret in ("123456789", "PRIVATE", "NEVER_SHARE"):
            self.assertNotIn(secret, json.dumps(result))

    def test_member_comparisons_and_week_assignment(self):
        content = io.BytesIO()
        with zipfile.ZipFile(content, "w") as archive:
            archive.writestr(
                "screen.js",
                "this.options.week=0;"
                + " " * 2500
                + "var request={applianceId:x,type:this.mode,week:this.options.week};"
                "a.getEnergyStatInfo(request);if(1==this.mode)doSomething();"
                "if(3===this.other)doSomething();",
            )
        hints = inspect_plugin(content.getvalue())["report_expressions"][0]
        self.assertEqual(
            hints["fields"], {"type": "this . v0", "week": "this . v1 . week"}
        )
        self.assertEqual(hints["nearby_comparisons"], ["1 == this . v0"])
        self.assertEqual(
            hints["week_assignments"], [{"relation": "same_path", "value": "0"}]
        )

    def test_unrelated_period_object_ignored(self):
        content = io.BytesIO()
        with zipfile.ZipFile(content, "w") as archive:
            archive.writestr(
                "unrelated.js",
                "const x={applianceId:id,type:t,week:w};"
                "const y={type:1};getEnergyStatInfo(y);",
            )
        self.assertEqual(inspect_plugin(content.getvalue())["report_expressions"], [])

    def test_empty(self):
        self.assertEqual(inspect_plugin(b"test")["status"], "unreadable_archive")
        content = io.BytesIO()
        with zipfile.ZipFile(content, "w") as archive:
            archive.writestr("no.js", 'url="/v1/api/other"')
        self.assertEqual(inspect_plugin(content.getvalue())["status"], "no_matches")


def ca_frame():
    frame = bytearray(85)
    frame[:3] = bytes((0xAA, 84, 0xCA))
    frame[9] = 3
    frame[27:30] = bytes((114, 60, 106))
    frame[-1] = (-sum(frame[1:])) & 255
    return bytes(frame)


class Reports(unittest.TestCase):
    def test_ca_live_frame(self):
        frame = bytearray(ca_frame())
        frame[11:14] = bytes((0x12, 0x57, 21))
        frame[25] = 0x11
        frame[-1] = (-sum(frame[1:-1])) & 255
        values = parse_ca(frame)
        self.assertTrue(CORE.issubset(values))
        self.assertTrue(values["refrigerator_door"])
        self.assertTrue(values["flex_zone_door"])
        self.assertFalse(values["freezer_door"])
        self.assertEqual(values["flex_zone_setting_temp"], 2)
        self.assertEqual(values["freezer_setting_temp"], -17)
        self.assertTrue(values["freezing_mode"])
        self.assertTrue(values["holiday_mode"])
        self.assertTrue(values["ca_storage_power"])
        self.assertEqual(values["ca_power_consumption_low"], 0)
        self.assertNotIn("energy_today", values)
        self.assertEqual(parse_ca(frame[:-1]), {})

    def test_lua_strict_status_and_privacy(self):
        raw = {
            "freezing_real_temperature": "-18",
            "refrigeration_real_temperature": "0",
            "storage_temperature": "nan",
            "flexzone_door_state": "off",
            "storage_door_state": "on",
            "freezer_door_state": "unknown",
            "intelligent_mode": "off",
            "variable_mode": "zero_fresh_mode",
            "humidity": "high",
            "freezing_sensor_error": "no",
            "storage_power": "on",
            "filter_element_use_percentage": "75",
            "secret": "NEVER_EXPORT",
            "accessToken": "PRIVATE",
        }
        values, info = parse_lua(
            {"applianceCode": "123", "status": json.dumps(raw)}, 123
        )
        self.assertEqual(values["refrigerator_actual_temp"], 0)
        self.assertFalse(values["flex_zone_door"])
        self.assertNotIn("freezer_door", values)
        self.assertNotIn("refrigerator_setting_temp", values)
        self.assertFalse(values["ca_freezing_sensor_error"])
        self.assertTrue(values["ca_storage_power"])
        self.assertEqual(values["ca_filter_element_use_percentage"], 75)
        self.assertEqual(values["variable_mode"], "zero_fresh")
        self.assertNotIn("secret", str(info))
        self.assertNotIn("NEVER_EXPORT", str(values))
        self.assertEqual(parse_lua({"status": {**raw, "applianceId": 456}}, 123)[0], {})
        self.assertEqual(parse_lua({"code": 9999, "data": raw}, 123)[0], {})
        values, info = parse_lua({**raw, "freezer_actual_temp": -19}, 123)
        self.assertNotIn("freezer_actual_temp", values)
        self.assertEqual(valid_value("refrigerator_actual_temp", 41, "°F"), 5)
        self.assertIsNone(valid_value("refrigerator_actual_temp", False))
        self.assertEqual(
            parse_lua({"storage_temperature": 7, "status": "x"}, 123)[0],
            {"refrigerator_setting_temp": 7},
        )

    def test_month_report_and_unconfirmed_time(self):
        r = parse_report(
            {
                "code": 0,
                "data": {
                    "this_month_statistics": 20.5,
                    "last_month_statistics": 34.2,
                    "this_month_doorOpenCount": 100,
                    "last_month_doorOpenCount": 135,
                    "this_month_doorOpenTime": 6.3,
                    "last_month_doorOpenTime": 8.1,
                },
            },
            123,
            period="month",
            week_divisor=1,
        )
        self.assertEqual(r.values["energy_last_month"], 34.2)
        self.assertEqual(r.values["door_open_count_month"], 100)
        self.assertEqual(r.values["door_open_count_last_month"], 135)
        self.assertEqual(r.values["raw_door_time_last_month"], 8.1)
        self.assertNotIn("door_open_duration_month", r.values)

    def test_daily_records_verify_scale_and_exact_date(self):
        for factor in (1, 10, 100, 1000):
            rows = [
                {
                    "reportDate": f"2026-12-{i:02d}",
                    "statistics": round(amount * factor, 3),
                    "doorOpenCount": i,
                    "doorOpenTime": 20,
                    "week": 1,
                    "timezone": "GMT+7",
                }
                for i, amount in enumerate([1.3, 1.1, 1.3, 1.1, 1.1, 0.7], 13)
            ]
            rows.reverse()
            data = {
                "dailyRecord": rows,
                "this_week_statistics": 6.6,
                "this_week_doorOpenTime": 120,
            }
            r = parse_report(
                {"code": 0, "data": data},
                123,
                week_divisor=1,
                today=date(2026, 12, 18),
                door_unit="s",
            )
            self.assertEqual(r.values["energy_today"], 0.7)
            self.assertEqual(r.records["divisor"], factor)
            self.assertEqual(r.values["door_open_count_today"], 18)
            self.assertEqual(r.values["door_open_duration_today"], 20)
            self.assertNotIn("2026", str(r.records))

    def test_invalid_daily_record_keeps_week(self):
        row = {"reportDate": "20261218", "statistics": 7}
        for rows, reason in [
            ([row], "incomplete_or_mismatched_total"),
            ([row, row], "duplicate_period"),
            ([{**row, "applianceId": "other"}], "device_mismatch"),
            ([{**row, "reportDate": "2026-12-17"}], "no_today"),
            ([{**row, "reportDate": "private"}], "unparsed_date"),
        ]:
            r = parse_report(
                {"code": 0, "data": {"dailyRecord": rows, "this_week_statistics": 6.6}},
                123,
                week_divisor=1,
                today=date(2026, 12, 18),
            )
            self.assertEqual(r.records["status"], reason)
            self.assertEqual(r.values, {"energy_week": 6.6})
            self.assertNotIn("private", str(r.records))

    def test_month_day_epoch_and_zero(self):
        rows = [
            {"reportDate": "2026/01/01", "statistics": 1000},
            {
                "reportDate": "1767286800000",
                "timezone": "+07:00",
                "statistics": 0,
                "doorOpenCount": 0,
            },
        ]
        result = parse_report(
            {"code": 0, "data": {"dailyRecord": rows, "this_month_statistics": 1.0}},
            123,
            week_divisor=1,
            period="month",
            today=date(2026, 1, 2),
        )
        self.assertEqual(
            result.values,
            {
                "energy_month": 1,
                "energy_today": 0,
                "energy_yesterday": 1,
                "door_open_count_today": 0,
            },
        )

    def test_year_record_no_double_count(self):
        rows = [
            {"reportDate": "2025-12", "statistics": 50.0},
            {"reportDate": "202601", "statistics": 30.1},
            {"reportDate": "2026-02-01", "statistics": 22.2},
            {"reportDate": "2026-03-01 00:00:00", "statistics": 11.7},
            {"reportDate": "202604", "statistics": 0},
        ]

        def parse(records, ref=11.7, month_kwh=None):
            data = {
                "yearRecord": records,
                "this_month_statistics": ref,
                "last_month_statistics": 22.2,
            }
            return parse_report(
                {"code": 0, "data": data},
                123,
                week_divisor=1,
                period="year",
                today=date(2026, 3, 18),
                month_kwh=month_kwh,
            )

        r = parse(rows[::-1])
        self.assertEqual(r.values, {"energy_year": 64.0})
        self.assertEqual(r.records["months_present"], 3)
        self.assertEqual(parse(rows, 0, 11.7).values, {"energy_year": 64.0})
        for bad in (
            parse(rows, 11.7, 12.1),
            parse(rows, 13),
            parse(rows[2:]),
            parse(rows + [rows[2]]),
            parse(rows, 0),
        ):
            self.assertEqual(bad.values, {})
            self.assertEqual(bad.status, "unrecognized")
            self.assertNotIn("2026", repr(bad.records))

    def test_record_date_formats_and_mask(self):
        for value in ("2026-2-1", "20260201001122", "02/01/2026"):
            r = parse_report(
                {
                    "code": 0,
                    "data": {
                        "this_month_statistics": 0.7,
                        "dailyRecord": [{"reportDate": value, "statistics": 7}],
                    },
                },
                123,
                period="month",
                week_divisor=1,
                today=date(2026, 2, 1),
            )
            if value == "02/01/2026":
                self.assertNotIn("energy_today", r.values)
                self.assertEqual(r.records["date_pattern"], "##/##/####")
            else:
                self.assertEqual(r.values["energy_today"], 0.7)
            self.assertNotIn("2026", repr(r.records))

    def test_week_scale(self):
        for divisor in (1, 10, 100, 1000):
            self.assertEqual(match_week_divisor(6.438 * divisor, "6,4"), divisor)
        for raw, target in [
            (0, 0),
            (0.01, 0.01),
            (1.7, 6.4),
            (6.4, 6.3),
            (True, 1),
            (None, "2"),
            (6.4, "NaN"),
            (6.4, "inf"),
        ]:
            self.assertIsNone(match_week_divisor(raw, target))

    def test_week_report_requires_matching_schema_and_confirmation(self):
        data = {
            "this_week_statistics": 6400.0,
            "last_week_statistics": 8700.0,
            "this_week_doorOpenCount": 15,
            "last_week_doorOpenCount": 19,
            "this_week_doorOpenTime": 1.1,
            "last_week_doorOpenTime": 3.7,
        }
        response = {"code": 0, "data": {**data, "accessToken": "SECRET"}}
        self.assertEqual(parse_report(response, 123).status, "unrecognized")
        report = parse_report(response, 123, week_divisor=0)
        self.assertEqual(report.status, "needs_confirmation")
        self.assertEqual(report.values, {"door_open_count_week": 15})
        self.assertEqual(report.week_raw, data)
        self.assertNotIn("SECRET", repr(report))
        self.assertNotIn("6400", repr(report.shape))
        for code in (0, "0"):
            response["code"] = code
            result = parse_report(response, 123, week_divisor=1000)
            self.assertEqual(
                result.values,
                {
                    "energy_week": 6.4,
                    "energy_last_week": 8.7,
                    "door_open_count_week": 15,
                    "door_open_count_last_week": 19,
                    "raw_door_time_week": 1.1,
                    "raw_door_time_last_week": 3.7,
                },
            )
            self.assertEqual(result.status, "available")
        response["data"]["applianceId"] = "999"
        self.assertEqual(parse_report(response, 123, week_divisor=1).week_raw, {})
        response["code"] = 10004
        self.assertEqual(parse_report(response, 123, week_divisor=1).week_raw, {})

    def test_door_duration_requires_separate_unit(self):
        data = {
            "this_week_statistics": 6.6,
            "this_week_doorOpenCount": 0,
            "this_week_doorOpenTime": 120,
            "last_week_doorOpenTime": 276,
        }
        report = parse_report({"code": 0, "data": data}, 123, week_divisor=1)
        self.assertEqual(
            report.values,
            {
                "energy_week": 6.6,
                "door_open_count_week": 0,
                "raw_door_time_week": 120,
                "raw_door_time_last_week": 276,
            },
        )
        self.assertNotIn("door_open_duration_week", report.values)
        self.assertEqual(match_door_unit(report.week_raw, "2,6"), "s")
        self.assertEqual(match_door_unit(report.week_raw, "156"), "min")
        for val in (None, 0, "nan", 1.2):
            self.assertIsNone(match_door_unit(report.week_raw, val))
        self.assertIsNone(match_door_unit({}, 2.6))
        for unit, expected in (("ms", 0.12), ("s", 120), ("min", 7200)):
            report = parse_report(
                {"code": 0, "data": data}, 123, week_divisor=1, door_unit=unit
            )
            self.assertEqual(report.values["door_open_duration_week"], expected)

    def test_daily_dates_only(self):
        payload = {
            "this_week_statistics": 6.6,
            "dailyStatistics": [
                {"date": "2026-12-17", "statistics": 1.1},
                {"date": "20261218", "energyWh": 500},
                {"date": "20261218", "statistics": 3, "applianceId": "other"},
            ],
        }

        def read():
            return parse_report(
                {"code": 0, "data": payload},
                123,
                week_divisor=1,
                today=date(2026, 12, 18),
            )

        self.assertEqual(read().values["energy_today"], 0.5)
        payload["2026-12-18"] = 0.7
        self.assertNotIn("energy_today", read().values)
        self.assertNotIn("2026-12-18", repr(read().shape))
        payload.pop("dailyStatistics")
        self.assertEqual(read().values["energy_today"], 0.7)
        payload.pop("2026-12-18")
        payload["days"] = [1, 2, 3, 4, 5, 6, 7]
        self.assertNotIn("energy_today", read().values)
        payload["this_day_statistics"] = 0
        self.assertEqual(read().values["energy_today"], 0)

    def test_week_invalid_values_and_explicit_unit(self):
        for bad in (True, None, -0.5, "inf", "NaN"):
            result = parse_report(
                {"code": 0, "data": {"this_week_statistics": bad}}, 123, week_divisor=1
            )
            self.assertEqual(result.values, {})
        for raw, unit, expected in (
            (0, "kWh", 0),
            (6400, "Wh", 6.4),
            (6.4, "kWh", 6.4),
            (3, "unknown", None),
        ):
            result = parse_report(
                {"code": 0, "data": {"this_week_statistics": raw, "unit": unit}},
                123,
                week_divisor=10,
            )
            self.assertEqual(result.values.get("energy_week"), expected)

    def test_totals(self):
        data = {
            "todayEnergy": {"value": "0.5", "unit": "kW·h"},
            "weekKwh": 6.4,
            "energyMonthWh": 20500,
            "yearlyEnergyKwh": "407.8",
            "doorOpenCountToday": 0,
            "doorOpenDurationTodaySeconds": 45,
        }
        report = parse_report({"retCode": "0", "result": data}, 123)
        self.assertEqual(report.status, "available")
        self.assertEqual(
            report.values,
            {
                "energy_today": 0.5,
                "energy_week": 6.4,
                "energy_month": 20.5,
                "energy_year": 407.8,
                "door_open_count_today": 0,
                "door_open_duration_today": 45,
            },
        )

    def test_missing_and_zero(self):
        for bad in [None, "", False, True, "NaN", "Inf", -1, [42]]:
            self.assertEqual(
                parse_report({"code": 0, "data": {"todayKWh": bad}}, 123).values, {}
            )
        self.assertEqual(
            parse_report({"code": 0, "data": {"todayKWh": 0}}, 123).values,
            {"energy_today": 0},
        )
        for data in (
            {"energyYear": 99},
            {"unit": "kWh", "year": "2026"},
            {"todayKwh": 1, "dailyKwh": 3},
            {"todayKwh": 9, "unit": "Wh"},
        ):
            self.assertEqual(
                parse_report({"code": 0, "data": data}, 123).status, "unrecognized"
            )

    def test_rejection(self):
        for obj in [
            {"code": 40002, "data": {"dayKwh": 1}},
            {"code": 0, "data": {"applianceId": 456, "dayKwh": 1}},
        ]:
            self.assertEqual(parse_report(obj, 123).status, "rejected")

    def test_rejection_hints(self):
        report = parse_report({"code": 10001, "data": None}, 123)
        self.assertEqual(report.hints, ("no_message",))
        self.assertEqual(report.values, {})
        for key, message in (
            ("msg", "参数type不能为空"),
            ("message", "Required parameter 'type' missing"),
        ):
            report = parse_report(
                {"code": 10001, key: message + " PRIVATE 123456789"}, 123
            )
            self.assertEqual(set(report.hints), {"parameter", "type", "missing"})
            self.assertNotIn("PRIVATE", repr(report))
            self.assertNotIn("123456789", repr(report))
        self.assertEqual(
            parse_report({"code": 10001, "msg": "PRIVATE"}, 123).hints,
            ("unclassified",),
        )

    def test_unsupported_type_and_week_hints(self):
        for message in ("Unsupported type", "不支持的类型"):
            report = parse_report({"code": 10004, "msg": message, "data": None}, 123)
            self.assertEqual(report.hints, ("unsupported", "type"))
            self.assertEqual(report.code, "10004")
            self.assertEqual(report.values, {})
        report = parse_report({"code": 10001, "msg": "week is required, integer"}, 123)
        self.assertEqual(set(report.hints), {"missing", "number", "week"})

    def test_code_zero_and_explicit_unit_hints(self):
        response = {
            "code": 0,
            "data": {"statEnergyUsed": "999", "unit": "kW·h", "period": "week"},
        }
        result = parse_report(response, 123)
        self.assertEqual(result.code, "0")
        self.assertEqual(result.status, "unrecognized")
        self.assertEqual(
            result.shape["data"],
            {"statEnergyUsed": "str", "unit": "str(kWh)", "period": "str(week)"},
        )
        self.assertEqual(result.values, {})
        self.assertNotIn("999", repr(result))
        response["data"].update(unit="PRIVATE", period="PRIVATE")
        self.assertNotIn("PRIVATE", repr(parse_report(response, 123)))

    def test_privacy(self):
        report = parse_report(
            {
                "code": 0,
                "data": {
                    "password": "SECRET",
                    "accessToken": "SECRET",
                    "applianceId": "123",
                    "energyList": [{"value": "SECRET", "name": "SECRET"}],
                },
            },
            123,
        )
        self.assertEqual(
            report.shape, {"code": "int", "data": {"energyList": [{"value": "str"}]}}
        )

    def test_temperature_frame(self):
        frame = ca_frame()
        self.assertEqual(
            temperatures(frame),
            {
                "refrigerator_actual_temp": 7,
                "freezer_actual_temp": -20,
                "flex_zone_actual_temp": 3,
            },
        )
        self.assertEqual(temperatures(frame[:-1]), {})
        self.assertEqual(temperatures(frame[:-1] + bytes([frame[-1] ^ 1])), {})

    def test_translations(self):
        def read(name):
            return json.loads((COMPONENT / name).read_text(encoding="utf-8"))

        en = read("strings.json")
        self.assertEqual(read("translations/en.json"), en)

        def shape(v):
            return (
                {k: shape(i) for k, i in v.items()} if isinstance(v, dict) else type(v)
            )

        self.assertEqual(shape(en), shape(read("translations/vi.json")))


class Cloud(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.cloud = Mock(spec=MideaCloud)
        self.cloud.login_with_backoff.return_value = True
        self.cloud.list_appliances.return_value = {
            123: {"type": 202, "model": "310A0792", "online": True},
            456: {"type": 172, "model": "AC", "online": True},
        }
        self.cloud.send_transparent.return_value = ca_frame()
        self.cloud._make_general_data.return_value = {
            "appId": "test",
            "clientType": "1",
            "format": "2",
            "deviceId": "device",
            "platformId": "1",
        }
        self.cloud._api_request.return_value = None
        self.client = Client(self.cloud)

    async def test_cloud_lua_without_lan_and_partial_response(self):
        self.cloud.last_api_code = 0
        full = {
            "freezing_real_temperature": -15,
            "left_variable_real_temperature": 0,
            "refrigeration_real_temperature": 4,
            "storage_temperature": 6,
            "freezing_temperature": -17,
            "left_flexzone_temperature": 1,
            "storage_door_state": "on",
            "freezer_door_state": "off",
            "flexzone_door_state": "off",
        }
        self.cloud._api_request.return_value = {"status": full}
        data = await self.client.read(123, False)
        self.assertEqual(data.live.values["freezer_actual_temp"], -15)
        self.assertEqual(set(data.live.sources.values()), {"lua"})
        self.cloud.send_transparent.assert_not_awaited()
        req = self.cloud._api_request.await_args.kwargs
        self.assertEqual(req["endpoint"], "/v1/device/status/lua/get")
        self.assertEqual(req["data"]["command"], {"query": {}})
        self.assertEqual(req["data"]["applianceCode"], "123")
        self.cloud._api_request.return_value = {
            "status": {"freezing_real_temperature": -16}
        }
        data = await self.client.read(123, False)
        self.assertEqual(data.live.values["freezer_actual_temp"], -16)
        self.assertEqual(data.live.sources["refrigerator_actual_temp"], "transparent")
        self.cloud._api_request.return_value = None
        self.cloud.send_transparent.return_value = None
        self.assertEqual((await self.client.read(123, False)).live.values, {})

    async def test_9999_compact_fallback(self):
        from midealan.cloud import bytes_to_dec_string

        self.cloud._security = Mock()
        self.cloud._security.aes_encrypt.return_value = b"opaque"
        self.cloud._security.aes_decrypt.return_value = bytes_to_dec_string(
            ca_frame()
        ).decode()
        self.cloud.last_api_code = 9999
        self.cloud.send_transparent.return_value = None

        async def get(endpoint, data):
            if endpoint.endswith("/lua/get"):
                self.cloud.last_api_code = 9999
                return None
            self.assertEqual(endpoint, "/v1/appliance/transparent/send")
            self.assertNotIn("platformId", data)
            self.assertEqual(data["applianceCode"], "123")
            self.cloud.last_api_code = 0
            return {"reply": "opaque"}

        self.cloud._api_request.side_effect = get
        for _ in range(2):
            result = await self.client.read(123, False)
            self.assertEqual(result.live.sources["freezer_actual_temp"], "compact")
            self.assertEqual(result.live.queries["lua"]["code"], 9999)
            self.assertNotIn("opaque", repr(result.live))
        self.cloud.send_transparent.assert_awaited_once()

    async def test_pinned_cloud_client_read_only(self):
        session = Mock()
        response = Mock()
        response.read = AsyncMock(
            return_value=b'{"code":0,"data":{"status":{"storage_door_state":"off","refrigeration_real_temperature":6}}}'
        )
        session.request = AsyncMock(return_value=response)
        cloud = get_midea_cloud("TSmartLife", session, "sample@example.invalid", "fake")
        cloud.set_access_token("test-session")
        from tsmartlife_client_test.client import Fridge
        from tsmartlife_client_test.status import Status

        status = Status()
        await Client(cloud)._lua(
            Fridge(123, "test", "310A0792", True, "synthetic-serial", "0"), status
        )
        request = session.request.await_args
        self.assertTrue(request.args[1].endswith("alias=/v1/device/status/lua/get"))
        payload = json.loads(request.kwargs["data"])
        self.assertNotIn("synthetic-serial", repr(payload))
        self.assertEqual(payload["command"], {"query": {}})
        self.assertEqual(
            status.values, {"refrigerator_door": False, "refrigerator_actual_temp": 6}
        )

    async def test_read(self):
        self.cloud.request_signed_proxy.return_value = {
            "code": 0,
            "data": {"weeklyKWh": 6.4},
        }
        self.assertEqual(list(await self.client.discover()), [123])
        data = await self.client.read(123, True)
        self.assertEqual(data.report.values, {"energy_week": 6.4})
        self.assertEqual(data.query_status, "ok")
        self.cloud.send_transparent.assert_awaited_once_with(
            123, bytes.fromhex("aa0bca000000000000030028")
        )
        self.cloud.list_appliances.assert_awaited_once()

    async def test_numeric_trial_only_on_target_and_pause_on_rejection(self):
        self.cloud.request_signed_proxy.return_value = {
            "code": 10001,
            "msg": "invalid parameter",
        }
        await self.client.read(123, False)
        self.cloud.request_signed_proxy.assert_not_awaited()
        for _ in range(2):
            data = await self.client.read(123, True)
            self.assertEqual(data.report.code, "10001")
            self.assertEqual(self.client.report_type_trial, 1)
            self.assertEqual(data.report.values, {})
        self.cloud.request_signed_proxy.assert_awaited_once_with(
            "/bx/v1/api/plugin/getEnergyStatisticsRep",
            {"applianceId": "123", "type": 1},
        )
        self.cloud.list_appliances.return_value[123]["model"] = "other"
        await Client(self.cloud).read(123, True)
        self.assertEqual(
            self.cloud.request_signed_proxy.await_args.args[1], {"applianceId": "123"}
        )

    async def test_weekly_refresh_continues_before_confirmation(self):
        self.client.extended = False
        self.client.week_divisor = 0
        self.cloud.request_signed_proxy.return_value = {
            "code": 0,
            "data": {"this_week_statistics": 6.4, "last_week_statistics": 8.7},
        }
        first = await self.client.read(123, True)
        self.assertEqual(first.report.status, "needs_confirmation")
        self.client.week_divisor = 1
        second = await self.client.read(123, True)
        self.assertEqual(
            second.report.values, {"energy_week": 6.4, "energy_last_week": 8.7}
        )
        self.assertEqual(self.cloud.request_signed_proxy.await_count, 2)
        self.assertEqual(
            self.cloud.request_signed_proxy.await_args.args[1],
            {"applianceId": "123", "type": 1},
        )

    async def test_extended_periods_and_local_day(self):
        self.cloud.request_signed_proxy.side_effect = [
            {
                "code": 0,
                "data": {"this_week_statistics": 6.6, "last_week_statistics": 8.7},
            },
            {
                "code": 0,
                "data": {
                    "this_month_statistics": 20500,
                    "unit": "Wh",
                    "days": {"20261218": 500},
                },
            },
            {"code": 0, "data": {"this_year_statistics": 407.8}},
        ]
        report = (await self.client.read(123, True, today=date(2026, 12, 18))).report
        self.assertEqual(
            report.values,
            {
                "energy_week": 6.6,
                "energy_last_week": 8.7,
                "energy_month": 20.5,
                "energy_year": 407.8,
                "energy_today": 0.5,
            },
        )
        self.assertEqual(
            [c.args[1] for c in self.cloud.request_signed_proxy.await_args_list],
            [{"applianceId": "123", "type": i} for i in (1, 2, 3)],
        )

    async def test_periods_isolated_and_wrong_scope_rejected(self):
        week = {"code": 0, "data": {"this_week_statistics": 6.6}}
        self.cloud.request_signed_proxy.side_effect = [
            week,
            {"code": 10004, "msg": "unsupported type"},
            week,
            {"code": 0, "data": {"this_week_statistics": 6.7}},
        ]
        for value in [6.6, 6.7]:
            report = (await self.client.read(123, True)).report
            self.assertEqual(report.values, {"energy_week": value})
            self.assertEqual(report.extras["month"].status, "rejected")
            self.assertEqual(report.extras["year"].status, "unrecognized")
        self.assertEqual(self.cloud.request_signed_proxy.await_count, 4)

    async def test_days_disagree_between_valid_periods(self):
        self.cloud.request_signed_proxy.side_effect = [
            {
                "code": 0,
                "data": {"this_week_statistics": 6.6, "this_day_statistics": 0.5},
            },
            {
                "code": 0,
                "data": {"this_month_statistics": 20.5, "today_statistics": 0.6},
            },
            {"code": 0, "data": {"this_year_statistics": 407.8, "todayKwh": 0.6}},
        ]
        report = (await self.client.read(123, True)).report
        self.assertEqual(report.hints, ("conflicting_day",))
        self.assertNotIn("energy_today", report.values)
        self.assertEqual(report.values["energy_year"], 407.8)

    async def test_incomplete_year_can_recover_and_daily_fallback(self):
        week = {"code": 0, "data": {"this_week_statistics": 6.5}}
        month = {
            "code": 0,
            "data": {
                "this_month_statistics": 2.3,
                "dailyRecord": [
                    {"reportDate": "20260201", "statistics": 10, "doorOpenCount": 5},
                    {"reportDate": "20260202", "statistics": 13, "doorOpenCount": 8},
                ],
            },
        }
        year = {
            "code": 0,
            "data": {
                "this_month_statistics": 2.3,
                "yearRecord": [
                    {"reportDate": "202601", "statistics": 30},
                    {"reportDate": "202602", "statistics": 2.3},
                ],
            },
        }
        self.cloud.request_signed_proxy.side_effect = [
            week,
            month,
            {"code": 0, "data": {"yearRecord": []}},
            week,
            month,
            year,
        ]
        first = (await self.client.read(123, True, today=date(2026, 2, 2))).report
        self.assertNotIn("energy_year", first.values)
        self.assertEqual(first.values["energy_today"], 1.3)
        self.assertEqual(first.values["door_open_count_today"], 8)
        second = (await self.client.read(123, True, today=date(2026, 2, 2))).report
        self.assertEqual(second.values["energy_year"], 32.3)
        self.assertEqual(
            second.extras["year"].records["month_reference"], "month_report"
        )

    async def test_timeout_and_extra_device_mismatch(self):
        week = {"code": 0, "data": {"this_week_statistics": 6.6}}
        self.cloud.request_signed_proxy.side_effect = [
            week,
            TimeoutError,
            {"code": 0, "data": {"applianceId": "888", "this_year_statistics": 55}},
            week,
            {"code": 0, "data": {"this_month_statistics": 19.5}},
        ]
        a = (await self.client.read(123, True)).report
        self.assertEqual(a.extras["month"].status, "connection_error")
        self.assertEqual(a.extras["year"].status, "rejected")
        self.assertEqual(a.values, {"energy_week": 6.6})
        b = (await self.client.read(123, True)).report
        self.assertEqual(b.values, {"energy_week": 6.6, "energy_month": 19.5})

    async def test_trial_does_not_imply_a_unit_or_period(self):
        self.cloud.request_signed_proxy.return_value = {
            "code": 0,
            "data": {"statEnergyUsed": 48, "type": 1, "week": 0},
        }
        snapshot = await self.client.read(123, True)
        self.assertEqual(snapshot.report.values, {})
        self.assertEqual(snapshot.report.status, "unrecognized")
        self.assertEqual(
            snapshot.report.shape["data"],
            {"statEnergyUsed": "int", "type": "int", "week": "int"},
        )
        await self.client.read(123, True)
        self.cloud.request_signed_proxy.assert_awaited_once()

    async def test_unavailable(self):
        with self.assertRaises(CloudUnavailable):
            await self.client.read(456, True)
        self.cloud.send_transparent.assert_not_awaited()
        self.cloud.request_signed_proxy.assert_not_awaited()

    async def test_refresh(self):
        devices = self.cloud.list_appliances.return_value
        self.cloud.last_api_code = 40002
        self.cloud.list_appliances.side_effect = [None, devices]
        await self.client.discover()
        self.cloud.invalidate_login.assert_called_once()
        self.assertEqual(self.cloud.login_with_backoff.await_count, 2)

    async def test_login_error(self):
        self.cloud.login_with_backoff.return_value = False
        self.cloud.last_api_code = 10004
        with self.assertRaises(LoginError):
            await self.client.discover()

    async def test_independent_failures(self):
        self.cloud.request_signed_proxy.return_value = {"code": 40002}
        self.assertEqual((await self.client.read(123, True)).report.status, "rejected")
        self.assertTrue((await self.client.read(123, True)).temperatures)
        self.cloud.request_signed_proxy.assert_awaited_once()
        self.cloud.send_transparent.side_effect = TimeoutError
        self.assertEqual((await self.client.read(123, False)).report.status, "disabled")

    async def test_real_transport_with_local_http_mock(self):
        session = Mock()
        response = Mock()
        response.json = AsyncMock(return_value={"code": 0, "data": {"yearKWh": 407.8}})
        session.request = AsyncMock(return_value=response)
        cloud = get_midea_cloud("TSmartLife", session, "sample@example.invalid", "fake")
        cloud.set_access_token("test-session")
        report = await Client(cloud)._report(123)
        self.assertEqual(report.values, {"energy_year": 407.8})
        request = session.request.await_args
        self.assertTrue(
            request.args[1].endswith("alias=/bx/v1/api/plugin/getEnergyStatisticsRep")
        )
        self.assertEqual(json.loads(request.kwargs["data"]), {"applianceId": "123"})
