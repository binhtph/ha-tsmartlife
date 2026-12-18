"""Read-only TSmartLife cloud adapter for CA refrigerators."""

import asyncio
import time
from dataclasses import dataclass

from aiohttp import ClientError
from midealan.cloud import AUTH_ERROR_CODES, MideaCloud
from midealan.devices.ca.message import MessageCAResponse, MessageQuery
from midealan.exceptions import MideaLanError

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
        self._paused: Report | None = None
        self.report_type_trial: int | None = None
        self.week_divisor = 0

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

    async def _report(self, appliance_id: int) -> Report:
        if self._paused is not None:
            return self._paused
        payload: dict[str, str | int] = {"applianceId": str(appliance_id)}
        fridge = self._known.get(appliance_id)
        self.report_type_trial = REPORT_TYPES.get(fridge.model) if fridge else None
        if self.report_type_trial is not None:
            payload["type"] = self.report_type_trial
        try:
            async with asyncio.timeout(20):
                response = await self.cloud.request_signed_proxy(REPORT_PATH, payload)
                report = parse_report(
                    response,
                    appliance_id,
                    week_divisor=self.week_divisor
                    if self.report_type_trial == 1
                    else None,
                )
        except API_ERRORS:
            return Report("connection_error")
        # A healthy account does not imply that its proxy supports this report.
        # Do not re-login or repeatedly send a request the server rejected.
        if report.status in {"rejected", "unrecognized", "route_unavailable"}:
            self._paused = report
        return report

    async def read(self, appliance_id: int, enable_report: bool) -> Snapshot:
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
            await self._report(appliance_id) if enable_report else Report("disabled")
        )
        return Snapshot(fridge.online, values, report, query_status, query_code)
