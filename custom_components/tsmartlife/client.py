"""Read-only TSmartLife cloud adapter for CA refrigerators."""

import asyncio
import time
from dataclasses import dataclass, field, replace
from datetime import date

from aiohttp import ClientError
from midealan.cloud import (
    AUTH_ERROR_CODES,
    TRANSPARENT_SEND_ALIAS,
    MideaCloud,
    bytes_to_dec_string,
    dec_string_to_bytes,
)
from midealan.devices.ca.message import MessageQuery
from midealan.exceptions import MideaLanError

from .const import DEFAULT_WEEK_DIVISOR, EXTRA_REPORTS
from .report import REPORT_PATH, REPORT_TYPES, Report, parse_report
from .status import ACTUAL, CORE, Status, parse_ca, parse_lua, safe_code

LUA_STATUS = "/v1/device/status/lua/get"

API_ERRORS = (
    MideaLanError,
    ClientError,
    TimeoutError,
    ValueError,
    LookupError,
    TypeError,
    AttributeError,
    OverflowError,
)


class LoginError(Exception):
    """Account authentication was rejected."""


class CloudUnavailable(Exception):
    """The cloud did not return a valid appliance list."""


@dataclass(frozen=True)
class Fridge:
    appliance_id: int
    name: str
    model: str
    online: bool
    # Model metadata from the signed-in user's list. Never exported to HA.
    sn: str = field(default="", repr=False)
    model_number: str = ""
    manufacturer: str = "0000"


@dataclass(frozen=True)
class Snapshot:
    online: bool
    temperatures: dict[str, float]
    report: Report
    query_status: str
    query_code: int | None = None
    live: Status = field(default_factory=Status)


def temperatures(frame: bytes) -> dict[str, float]:
    """Extract only measured temperatures from a CA response."""
    return {k: v for k, v in parse_ca(frame).items() if k in ACTUAL}


class Client:
    """One authenticated cloud session per selected appliance."""

    def __init__(self, cloud: MideaCloud) -> None:
        self.cloud = cloud
        self._known: dict[int, Fridge] = {}
        self._listed = 0.0
        self._paused: dict[int | None, Report] = {}
        self.report_type_trial: int | None = None
        self.week_divisor = DEFAULT_WEEK_DIVISOR
        self.door_unit: str | None = None
        self.extended = True
        self._compact: set[int] = set()

    async def discover(self) -> dict[int, Fridge]:
        """Refresh account membership, renewing an expired session once."""
        try:
            async with asyncio.timeout(60):
                for attempt in range(2):
                    if not await self.cloud.login_with_backoff():
                        if self.cloud.last_api_code in (None, 0):
                            raise CloudUnavailable
                        raise LoginError
                    devices = await self.cloud.list_appliances(None)
                    if devices is not None:
                        break
                    if self.cloud.last_api_code not in AUTH_ERROR_CODES:
                        raise CloudUnavailable
                    self.cloud.invalidate_login()
                    if attempt:
                        raise LoginError
                self._known = {
                    appliance_id: Fridge(
                        appliance_id,
                        info.get("name") or "Toshiba",
                        info.get("model") or "CA",
                        info.get("online") is True,
                        info.get("sn") or "",
                        str(info.get("model_number") or "0"),
                        info.get("manufacturer_code") or "0000",
                    )
                    for appliance_id, info in devices.items()
                    if info.get("type") == 0xCA
                }
                self._listed = time.monotonic()
                return self._known
        except API_ERRORS:
            raise CloudUnavailable from None

    async def _request_report(
        self,
        appliance_id: int,
        report_type: int | None,
        today: date | None,
        *,
        month_kwh: float | None = None,
    ) -> Report:
        if report_type in self._paused:
            return self._paused[report_type]
        payload: dict[str, str | int] = {"applianceId": str(appliance_id)}
        if report_type is not None:
            payload["type"] = report_type
        try:
            async with asyncio.timeout(20):
                response = await self.cloud.request_signed_proxy(REPORT_PATH, payload)
                report = parse_report(
                    response,
                    appliance_id,
                    week_divisor=self.week_divisor if report_type is not None else None,
                    period=EXTRA_REPORTS.get(report_type, "week"),
                    today=today,
                    door_unit=self.door_unit,
                    month_kwh=month_kwh,
                )
        except API_ERRORS:
            return Report("connection_error")
        # Never reuse stale readings. Only cache terminal failures per report type.
        if report.status in {"rejected", "route_unavailable"} or (
            report.status == "unrecognized" and not report.records
        ):
            self._paused[report_type] = replace(report, values={}, week_raw={})
        return report

    async def _report(self, appliance_id: int, today: date | None = None) -> Report:
        fridge = self._known.get(appliance_id)
        self.report_type_trial = REPORT_TYPES.get(fridge.model) if fridge else None
        main = await self._request_report(appliance_id, self.report_type_trial, today)
        if (
            not self.extended
            or self.report_type_trial != 1
            or main.status != "available"
            or "this_week_statistics" not in main.week_raw
            or "energy_week" not in main.values
        ):
            return main
        values = dict(main.values)
        hints = main.hints
        extras = {}
        for report_type, period in EXTRA_REPORTS.items():
            key = f"energy_{period}"
            if key in values:
                continue
            extra = await self._request_report(
                appliance_id, report_type, today, month_kwh=values.get("energy_month")
            )
            extras[period] = extra
            if extra.status == "available":
                values[key] = extra.values[key]
                for name in extra.values:
                    if name in (key, "energy_today"):
                        continue
                    if name in values and values[name] != extra.values[name]:
                        values.pop(name)
                        hints += ("conflicting_" + name,)
                    else:
                        values[name] = extra.values[name]
                if "conflicting_day" in extra.hints:
                    values.pop("energy_today", None)
                    hints += ("conflicting_day",)
                elif (
                    "conflicting_day" not in hints
                    and (day := extra.values.get("energy_today")) is not None
                ):
                    if "energy_today" in values and values["energy_today"] != day:
                        values.pop("energy_today")
                        hints += ("conflicting_day",)
                    else:
                        values["energy_today"] = day
            elif "authorization" in extra.hints or extra.status == "route_unavailable":
                break
        return replace(main, values=values, hints=hints, extras=extras)

    def _base(self, appliance_id):
        # Only include fields accepted by the device endpoints. The library adds
        # the request ID, timestamp and authenticated headers in _api_request.
        general = self.cloud._make_general_data()
        body = {
            key: general[key]
            for key in ("clientType", "appId", "format", "deviceId")
            if key in general
        }
        body["applianceCode"] = str(appliance_id)
        return body

    async def _lua(self, fridge, status):
        """Ask the server to query the fridge. No local execution of vendor code."""
        try:
            data = self._base(fridge.appliance_id)
            data["command"] = {"query": {}}
            if fridge.sn:
                data.update(
                    {
                        "iotAppId": data["appId"],
                        "applianceMFCode": fridge.manufacturer,
                        "applianceType": "0xCA",
                        "modelNumber": fridge.model_number,
                        "applianceSn": self.cloud._security.aes_encrypt_with_fixed_key(
                            fridge.sn.encode("ascii")
                        ).hex(),
                        "version": "0",
                        "encryptedType": "2",
                    }
                )
            async with asyncio.timeout(12):
                reply = await self.cloud._api_request(endpoint=LUA_STATUS, data=data)
            code = safe_code(self.cloud.last_api_code)
            if code not in (0, None) or reply is None:
                status.add(
                    "lua",
                    {},
                    {"status": "rejected" if code else "no_reply", "code": code},
                )
                return
            values, info = parse_lua(reply, fridge.appliance_id)
            status.add("lua", values, {**info, "code": code})
        except API_ERRORS:
            status.add("lua", {}, {"status": "connection_error"})

    async def _compact_query(self, appliance_id, query):
        """The same CA query with only the standard transparent request fields."""
        body = self._base(appliance_id)
        body.update(
            order=self.cloud._security.aes_encrypt(bytes_to_dec_string(query)).hex(),
            timestamp="true",
            isFull="false",
        )
        result = await self.cloud._api_request(
            endpoint=TRANSPARENT_SEND_ALIAS, data=body
        )
        if not isinstance(result, dict) or not result.get("reply"):
            return None
        if any(
            str(result[k]) != str(appliance_id)
            for k in ("applianceCode", "applianceId")
            if k in result
        ):
            return None
        return dec_string_to_bytes(self.cloud._security.aes_decrypt(result["reply"]))

    async def _status(self, fridge: Fridge) -> Status:
        live = Status()
        if not fridge.online:
            return live
        aid = fridge.appliance_id
        target = fridge.model == "310A0792"
        if target:
            await self._lua(fridge, live)
            result = live.queries["lua"]
            if (
                CORE.issubset(live.values)
                or result.get("code") in AUTH_ERROR_CODES
                or result["status"] == "device_mismatch"
            ):
                return live
        query = bytes(MessageQuery(0).serialize())
        # Retain the existing transport for working deployments. Only try the
        # narrower envelope if the original request failed with code 9999.
        methods = ("compact",) if aid in self._compact else ("transparent", "compact")
        for method in methods:
            try:
                async with asyncio.timeout(12):
                    if method == "compact":
                        frame = await self._compact_query(aid, query)
                    else:
                        frame = await self.cloud.send_transparent(aid, query)
                code = safe_code(self.cloud.last_api_code)
                values = parse_ca(frame) if frame else {}
                if not target:
                    values = {k: v for k, v in values.items() if k in ACTUAL}
                live.add(
                    method,
                    values,
                    {
                        "code": code,
                        "status": "ok"
                        if values
                        else "invalid_frame"
                        if frame
                        else "no_reply",
                    },
                )
                if method == "compact" and values:
                    self._compact.add(aid)
                if not target or frame or code != 9999:
                    break
            except API_ERRORS:
                live.add(method, {}, {"status": "connection_error"})
                break
        return live

    async def read(
        self,
        appliance_id: int,
        enable_report: bool,
        *,
        today: date | None = None,
        previous_report: Report | None = None,
    ) -> Snapshot:
        """Keep status and optional report failures independent."""
        if not self._listed or time.monotonic() - self._listed >= 60:
            await self.discover()
        fridge = self._known.get(appliance_id)
        if fridge is None:
            raise CloudUnavailable
        live = await self._status(fridge)
        values = {k: v for k, v in live.values.items() if k in ACTUAL}
        source = next((live.sources[k] for k in ACTUAL if k in live.sources), None)
        last = live.queries.get(source) or next(reversed(live.queries.values()), {})
        query_status = (
            "ok"
            if values
            else "no_temperature"
            if live.values
            else last.get("status", "offline")
        )
        report = Report("disabled")
        if enable_report:
            report = previous_report or await self._report(appliance_id, today)
        return Snapshot(
            fridge.online, values, report, query_status, last.get("code"), live
        )
