"""Interpret explicit refrigerator totals and produce value-free diagnostics."""

import math
import re
from dataclasses import dataclass, field
from typing import Any

from .const import PERIODS

# On 310A0792 type 1 without week returns this_week_* and last_week_*.
# The observed response had no explicit energy or door-time unit.
REPORT_PATH = "/bx/v1/api/plugin/getEnergyStatisticsRep"
REPORT_TYPES = {"310A0792": 1}
WEEK_DIVISORS = (1, 10, 100, 1000)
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
    hints: tuple[str, ...] = ()
    # Local HA attributes only. Never include these readings in diagnostics.
    week_raw: dict[str, float] = field(default_factory=dict)


def _error_hints(response: dict[str, Any]) -> tuple[str, ...]:
    """Only emit fixed labels, never the message, IDs or arbitrary text."""
    messages = [
        value[:1024].casefold()
        for source in (response, response.get("data"), response.get("result"))
        if isinstance(source, dict)
        for key in (
            "msg",
            "message",
            "errorMsg",
            "errorMessage",
            "error",
            "desc",
            "retMsg",
        )
        if isinstance(value := source.get(key), str) and value.strip()
    ]
    if not messages:
        return ("no_message",)
    text = " ".join(messages)
    labels = {
        "parameter": r"param|argument|参数|tham số",
        "missing": r"missing|required|empty|not null|缺少|必填|不能为空|不为空|thiếu",
        "invalid": r"invalid|illegal|incorrect|format|无效|错误|格式|非法|không hợp lệ",
        "authorization": r"permission|unauthori[sz]ed|forbidden|token|login|权限|登录|授权|đăng nhập",
        "signature": r"signature|签名",
        "unsupported": r"unsupported|not supported|不支持",
        "applianceId": r"appliance_?id|设备编号",
        "type": r"(?<![a-z])type(?![a-z])|类型",
        "week": r"(?<![a-z])week(?![a-z])|星期|周|tuần",
        "number": r"integer|numeric|number|整数|数字",
        "string": r"string|字符串",
        "date": r"date|日期",
        "time": r"time|时间",
    }
    return tuple(
        label for label, pattern in labels.items() if re.search(pattern, text)
    ) or ("unclassified",)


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
            "data|result|energy|total|elec|kwh|power|unit|day|week|month|year|door|report|list|stat|code|time|value|count|date|usage|consum|amount|period|quantity|duration|average|^type$|^start$|^end$|^sum$|^detail$|^range$",
            name,
            re.IGNORECASE,
        ):
            if (
                isinstance(value, str)
                and _key(name) in {"unit", "energyunit"}
                and _key(value) in DIVISORS
            ):
                result[name] = "str(Wh)" if _key(value) == "wh" else "str(kWh)"
            elif (
                isinstance(value, str)
                and _key(name) in {"period", "type"}
                and _key(value) in PERIOD_NAMES
            ):
                result[name] = f"str({_key(value)})"
            else:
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


def match_week_divisor(raw: Any, app_kwh: Any) -> int | None:
    """Compare a positive app total at display precision, never fit an arbitrary ratio."""
    source = _number(raw)
    target = _number(str(app_kwh).strip().replace(",", "."))
    if not source or not target or target < 0.1:
        return None
    candidates = [
        divisor
        for divisor in WEEK_DIVISORS
        if abs(source / divisor - target) <= 0.05000001
    ]
    return candidates[0] if len(candidates) == 1 else None


def _week_readings(payload: dict[str, Any]) -> dict[str, float]:
    """Read only the six fields seen on 310A0792. No duration conversion."""
    readings = {}
    for period in ("this_week", "last_week"):
        for suffix in ("statistics", "doorOpenCount", "doorOpenTime"):
            key = f"{period}_{suffix}"
            value = _number(payload.get(key))
            if value is None:
                continue
            if suffix == "doorOpenCount":
                if not value.is_integer():
                    continue
                value = int(value)
            readings[key] = value
    return readings


def parse_report(
    response: dict[str, Any], appliance_id: int, *, week_divisor: int | None = None
) -> Report:
    """Parse a single successful response, scoped to the selected appliance."""
    shape = _shape(response)
    for name in ("code", "retCode"):
        if name in response and str(response[name]) != "0":
            code = str(response[name])
            return Report(
                "route_unavailable" if code == "40404" else "rejected",
                code=code if re.fullmatch(r"-?[0-9]{1,9}", code) else None,
                shape=shape,
                hints=_error_hints(response),
            )
    if "code" not in response and "retCode" not in response:
        return Report("unrecognized", shape=shape)
    payload = response.get("result", response.get("data"))
    if payload is None or payload == {} or payload == []:
        return Report("empty", code="0", shape=shape)
    if not isinstance(payload, dict):
        return Report("unrecognized", code="0", shape=shape)
    for obj in (response, payload):
        for key in ("applianceId", "applianceCode"):
            if key in obj and str(obj[key]) != str(appliance_id):
                return Report(
                    "rejected", code="0", shape=shape, hints=("device_mismatch",)
                )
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
    week_raw = {}
    if week_divisor is not None and "this_week_statistics" in payload:
        week_raw = _week_readings(payload)
        current = week_raw.get("this_week_statistics")
        if current is not None and "energy_week" not in values:
            units = {
                _key(str(fields[k])) for k in ("energyunit", "unit") if k in fields
            }
            if units:
                # An explicit unit takes precedence over a stored conversion.
                divisor = DIVISORS.get(next(iter(units))) if len(units) == 1 else None
                if divisor is None:
                    return Report(
                        "unrecognized",
                        code="0",
                        shape=shape,
                        hints=("unknown_unit",),
                        week_raw=week_raw,
                    )
            elif type(week_divisor) is int and week_divisor in WEEK_DIVISORS:
                divisor = week_divisor
            else:
                return Report(
                    "needs_confirmation",
                    values,
                    code="0",
                    shape=shape,
                    week_raw=week_raw,
                )
            values["energy_week"] = current / divisor
    if not any(k.startswith("energy_") for k in values):
        return Report("unrecognized", code="0", shape=shape, week_raw=week_raw)
    return Report("available", values, code="0", shape=shape, week_raw=week_raw)
