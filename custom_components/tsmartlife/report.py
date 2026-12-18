"""Interpret explicit refrigerator totals and produce value-free diagnostics."""

import math
import re
from dataclasses import dataclass, field
from typing import Any

from .const import PERIODS

# Both forms occur in the 310A0792 plugin. The unprefixed route returned
# 40404. The /bx route and the report payload still need live validation.
REPORT_PATH = "/bx/v1/api/plugin/getEnergyStatisticsRep"
PERIOD_NAMES = {
    "today": ("today", "day", "daily"),
    "week": ("week", "weekly", "thisweek"),
    "month": ("month", "monthly", "thismonth"),
    "year": ("year", "yearly", "thisyear"),
}
DIVISORS = {"kwh": 1, "wh": 1000}


@dataclass(frozen=True)
class Report:
    """A failure or a missing field must never look like a zero reading."""

    status: str
    values: dict[str, float] = field(default_factory=dict)
    code: str | None = None
    shape: dict[str, Any] = field(default_factory=dict)


def _key(value: str) -> str:
    return value.lower().replace("_", "").replace("-", "").replace("·", "").strip()


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (str, float, int)):
        return None
    try:
        num = float(value)
    except (ValueError, OverflowError):
        return None
    return num if math.isfinite(num) and num >= 0 else None


def _shape(obj: Any, depth: int = 0) -> Any:
    """Keep only report-related keys and types. Never save raw response values."""
    if depth >= 4:
        return type(obj).__name__
    if isinstance(obj, list):
        return [_shape(obj[0], depth + 1)] if obj else []
    if not isinstance(obj, dict):
        return type(obj).__name__
    result = {}
    for name, value in list(obj.items())[:40]:
        if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z_]{1,48}", name):
            continue
        if re.search(
            "token|pass|key|account|mail|name|serial|user|secret|session",
            name,
            re.IGNORECASE,
        ):
            continue
        if re.search(
            "data|result|energy|total|elec|kwh|power|unit|day|week|month|year|door|report|list|stat|code|time|value|count|date|usage|consum|amount|period|quantity|duration|average",
            name,
            re.IGNORECASE,
        ):
            result[name] = _shape(value, depth + 1)
    return result


def _period_value(data: dict[str, Any], period: str) -> float | None:
    """Accept a named current period with an explicit unit. Reject conflicts."""
    readings = set()
    global_unit = _key(str(data.get("energyunit", data.get("unit", ""))))
    for alias in PERIOD_NAMES[period]:
        for label in (alias, alias + "energy", "energy" + alias, alias + "consumption"):
            for suffix in ("", "wh", "kwh"):
                name = label + suffix
                if name not in data:
                    continue
                raw = data[name]
                # A bare "year" or "month" can be a calendar label.
                if label == alias and not suffix and not isinstance(raw, dict):
                    continue
                unit = global_unit
                if isinstance(raw, dict):
                    unit = _key(str(raw.get("unit", unit)))
                    raw = raw.get("value")
                if suffix and unit and unit != suffix:
                    return None
                unit = suffix or unit
                value = _number(raw)
                if value is not None and unit in DIVISORS:
                    readings.add(value / DIVISORS[unit])
    return readings.pop() if len(readings) == 1 else None


def parse_report(response: dict[str, Any], appliance_id: int) -> Report:
    """Parse a single successful response, scoped to the selected appliance."""
    shape = _shape(response)
    for name in ("code", "retCode"):
        if name in response and str(response[name]) != "0":
            code = str(response[name])
            return Report(
                "route_unavailable" if code == "40404" else "rejected",
                code=code if re.fullmatch(r"-?[0-9]{1,9}", code) else None,
                shape=shape,
            )
    if "code" not in response and "retCode" not in response:
        return Report("unrecognized", shape=shape)
    payload = response.get("result", response.get("data"))
    if payload is None or payload == {} or payload == []:
        return Report("empty", shape=shape)
    if not isinstance(payload, dict):
        return Report("unrecognized", shape=shape)
    for obj in (response, payload):
        for key in ("applianceId", "applianceCode"):
            if key in obj and str(obj[key]) != str(appliance_id):
                return Report("rejected", shape=shape)
    fields = {_key(key): value for key, value in payload.items()}
    values = {}
    for period in PERIODS:
        if (value := _period_value(fields, period)) is not None:
            values[f"energy_{period}"] = value
    count = _number(fields.get("dooropencounttoday"))
    if count is not None and count.is_integer():
        values["door_open_count_today"] = int(count)
    duration = _number(fields.get("dooropendurationtodayseconds"))
    if duration is not None:
        values["door_open_duration_today"] = duration
    if not any(k.startswith("energy_") for k in values):
        return Report("unrecognized", shape=shape)
    status = "available"
    return Report(status, values, shape=shape)
