"""Check dated 310A0792 records against independently named totals."""

import math
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any


def number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (str, float, int)):
        return None
    try:
        num = float(value)
    except (ValueError, OverflowError):
        return None
    return num if math.isfinite(num) and num >= 0 else None


def _record_date(row, monthly):
    """Use the calendar date in the report. Epochs require a known offset."""
    value = str(row.get("reportDate", "")).strip()
    if not value or len(value) > 64:
        return None, "unknown"
    try:
        if re.fullmatch(r"\d{10}|\d{13}", value):
            offset = re.fullmatch(
                r"(?:UTC|GMT)?([+-]?\d{1,2})(?::?([0-5]\d))?",
                str(row.get("timezone", "")).strip(),
                re.IGNORECASE,
            )
            if not offset or abs(int(offset[1])) > 14:
                return None, "epoch_unknown_zone"
            minutes = abs(int(offset[1])) * 60 + int(offset[2] or 0)
            if offset[1].startswith("-"):
                minutes = -minutes
            tz = timezone(timedelta(minutes=minutes))
            stamp = int(value) / (1000 if len(value) == 13 else 1)
            return datetime.fromtimestamp(stamp, tz).date(), "epoch"
        if monthly and (m := re.fullmatch(r"(\d{4})(?:[-./](\d{1,2})|(\d{2}))", value)):
            return date(int(m[1]), int(m[2] or m[3]), 1), "year_month"
        if re.fullmatch(r"\d{14}", value):
            stamp = datetime.fromisoformat(value[:8] + "T" + value[8:])
            return stamp.date(), "compact_datetime"
        if m := re.fullmatch(r"(\d{4})([-./])(\d{1,2})\2(\d{1,2})", value):
            return date(int(m[1]), int(m[3]), int(m[4])), "calendar_date"
        if re.fullmatch(r"\d{8}", value):
            return date.fromisoformat(value), "calendar_date"
        if re.match(r"\d{4}-\d{2}-\d{2}[T ]", value):
            return datetime.fromisoformat(value).date(), "iso_datetime"
    except (ValueError, OverflowError, OSError):
        return None, "invalid"
    return None, "unknown"


def _divisor(rows, reference, scale):
    """Do not assume an integral row has the same scale as the period total."""
    readings = [number(row.get("statistics")) for row in rows]
    if not readings or None in readings or reference is None:
        return None
    units = {
        str(row[k]).lower().strip().replace("·", "")
        for row in rows
        for k in ("energyUnit", "unit")
        if k in row
    }
    if units:
        if units not in ({"wh"}, {"kwh"}):
            return None
        possible = (1000,) if units == {"wh"} else (1,)
    else:
        possible = (1, 10, 100, 1000)
    total = sum(readings)
    if not math.isfinite(total):
        return None
    if total == reference == 0:
        return scale if not units else possible[0]
    matches = [
        factor for factor in possible if abs(total / factor - reference) <= 0.05000001
    ]
    return matches[0] if len(matches) == 1 else None


def read_records(payload, period, today, scale, appliance_id, door_seconds, month_kwh):
    """Return validated sensor updates and value-free diagnostic labels."""
    yearly = period == "year"
    key = "yearRecord" if yearly else "dailyRecord"
    if key not in payload:
        return {}, {}
    rows = payload[key]
    info = {"source": key, "status": "invalid_records"}
    values = {}
    if not isinstance(rows, list) or not today or not 0 < len(rows) <= 366:
        return values, info
    info["row_count"] = len(rows)
    indexed = {}
    formats = set()
    for row in rows:
        if not isinstance(row, dict):
            return values, info
        if any(
            str(row[k]) != str(appliance_id)
            for k in ("applianceId", "applianceCode")
            if k in row
        ):
            info["status"] = "device_mismatch"
            return values, info
        when, kind = _record_date(row, yearly)
        formats.add(kind)
        info["date_formats"] = sorted(formats)
        if when is None:
            info["status"] = "unparsed_date"
            raw = str(row.get("reportDate", "")).strip()
            if re.fullmatch(r"[0-9T Z:./+-]{1,32}", raw):
                info["date_pattern"] = re.sub(r"[0-9]", "#", raw)
            return values, info
        when = when.replace(day=1) if yearly else when
        if when in indexed:
            info["status"] = "duplicate_period"
            return values, info
        indexed[when] = row

    if yearly:
        months = [date(today.year, m, 1) for m in range(1, today.month + 1)]
        selected = [indexed[d] for d in months if d in indexed]
        info["months_present"] = len(selected)
        if len(selected) != len(months):
            info["status"] = "incomplete_year"
            return values, info
        # Prefer the independent type 2 total. Never add the current month twice.
        current = number(month_kwh)
        if current is not None:
            info["month_reference"] = "month_report"
        elif raw := number(payload.get("this_month_statistics")):
            current = raw / scale
            info["month_reference"] = "year_report"
        if not current:
            info["status"] = "month_reference_missing_or_zero"
            return values, info
        divisor = _divisor([selected[-1]], current, scale)
        if not divisor:
            info["status"] = "month_reference_mismatch"
            return values, info
        amounts = [number(row.get("statistics")) for row in selected]
        if None in amounts or not math.isfinite(sum(amounts)):
            info["status"] = "invalid_month"
            return values, info
        units = {
            str(row[k]).strip().lower().replace("·", "")
            for row in selected
            for k in ("energyUnit", "unit")
            if k in row
        }
        if any({"wh": 1000, "kwh": 1}.get(u) != divisor for u in units):
            info["status"] = "inconsistent_units"
            return values, info
        values["energy_year"] = round(sum(amounts) / divisor, 6)
        info.update(status="validated", divisor=divisor)
        return values, info

    if today not in indexed:
        info["status"] = "no_today"
        return values, info
    row = indexed[today]
    yesterday = today - timedelta(days=1)
    for when, suffix in ((today, "today"), (yesterday, "yesterday")):
        sample = indexed.get(when, {})
        if (seconds_raw := number(sample.get("doorOpenTime"))) is not None:
            values["raw_door_time_" + suffix] = seconds_raw
        if (
            count := number(sample.get("doorOpenCount"))
        ) is not None and count.is_integer():
            values["door_open_count_" + suffix] = int(count)
    # Support both Sunday and Monday week starts without inferring array order.
    lengths = (
        [today.day]
        if period == "month"
        else [today.isoweekday() % 7 + 1, today.isoweekday()]
    )
    total = number(payload.get(f"this_{period}_statistics"))
    reference = total / scale if total is not None else None
    candidates = []
    for days in lengths:
        dates = [today - timedelta(days=i) for i in range(days)]
        if not all(d in indexed for d in dates):
            continue
        selected = [indexed[d] for d in dates]
        if divisor := _divisor(selected, reference, scale):
            candidates.append((divisor, selected))
    scales = {divisor for divisor, _ in candidates}
    if len(scales) != 1:
        info["status"] = "incomplete_or_mismatched_total"
        return values, info
    divisor = scales.pop()
    values["energy_today"] = round(number(row["statistics"]) / divisor, 6)
    if any(len(selected) > 1 for _, selected in candidates):
        values["energy_yesterday"] = round(
            number(indexed[yesterday]["statistics"]) / divisor, 6
        )
    info.update(status="validated", divisor=divisor)
    # A daily duration may use different units from the weekly summary.
    duration = number(payload.get(f"this_{period}_doorOpenTime"))
    if (
        period == "week"
        and door_seconds
        and duration is not None
        and len(candidates) == 1
    ):
        times = [number(r.get("doorOpenTime")) for r in candidates[0][1]]
        if None not in times and math.isclose(
            sum(times), duration, rel_tol=0, abs_tol=0.05
        ):
            seconds = times[0] * door_seconds
            if math.isfinite(seconds):
                values["door_open_duration_today"] = round(seconds, 3)
            if len(times) > 1 and math.isfinite(times[1] * door_seconds):
                values["door_open_duration_yesterday"] = round(
                    times[1] * door_seconds, 3
                )
    return values, info
