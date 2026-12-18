"""Read-only TSmartLife cloud adapter for CA refrigerators."""

import asyncio
import time
from dataclasses import dataclass, replace
from datetime import date

from aiohttp import ClientError
from midealan.cloud import AUTH_ERROR_CODES, MideaCloud
from midealan.devices.ca.message import MessageCAResponse, MessageQuery
from midealan.exceptions import MideaLanError

from .const import DEFAULT_WEEK_DIVISOR, EXTRA_REPORTS
from .report import REPORT_PATH, REPORT_TYPES, Report, parse_report

API_ERRORS = (
    MideaLanError,
    ClientError,
    TimeoutError,
    ValueError,
    LookupError,
    TypeError,
    AttributeError,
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


@dataclass(frozen=True)
class Snapshot:
    online: bool
    temperatures: dict[str, float]
    report: Report
    query_status: str
    query_code: int | None = None


def temperatures(frame: bytes) -> dict[str, float]:
    """Only accept complete CA general responses with a valid checksum."""
    if (
        len(frame) < 42
        or frame[0] != 0xAA
        or frame[1] != len(frame) - 1
        or frame[2] != 0xCA
        or frame[9:11] != b"\x03\x00"
        or sum(frame[1:]) % 256
    ):
        return {}
    response = MessageCAResponse(frame)
    values = {}
    for zone in ("refrigerator", "freezer", "flex_zone"):
        key = f"{zone}_actual_temp"
        value = getattr(response, key, None)
        if isinstance(value, (int, float)) and -40 <= value <= 50:
            values[key] = value
    return values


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
                for name in ("door_open_count_today", "door_open_duration_today"):
                    if name not in extra.values:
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

    async def read(
        self, appliance_id: int, enable_report: bool, *, today: date | None = None
    ) -> Snapshot:
        """Keep status and optional report failures independent."""
        if not self._listed or time.monotonic() - self._listed >= 60:
            await self.discover()
        fridge = self._known.get(appliance_id)
        if fridge is None:
            raise CloudUnavailable
        values = {}
        query_status = "offline"
        query_code = None
        if fridge.online:
            try:
                async with asyncio.timeout(15):
                    query = bytes(MessageQuery(0).serialize())
                    frame = await self.cloud.send_transparent(appliance_id, query)
                    code = self.cloud.last_api_code
                    if type(code) is int:
                        query_code = code
                    values = temperatures(frame) if frame else {}
                    query_status = (
                        "ok" if values else "invalid_frame" if frame else "no_reply"
                    )
            except API_ERRORS:
                query_status = "connection_error"
        report = (
            await self._report(appliance_id, today)
            if enable_report
            else Report("disabled")
        )
        return Snapshot(fridge.online, values, report, query_status, query_code)
