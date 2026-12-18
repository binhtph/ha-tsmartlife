"""Normalize read-only CA status from the cloud Lua API and AA frames."""

import json
import math
import re
from dataclasses import dataclass, field

from midealan.devices.ca.message import MessageCAResponse

from .const import DEFAULT_STATUS_POLL, STATUS_POLL_CHOICES
from .telemetry import EXTRA_KEYS, PREFIX, optional_value

ZONES = ("refrigerator", "flex_zone", "freezer")
ACTUAL = tuple(f"{zone}_actual_temp" for zone in ZONES)
SETTINGS = tuple(f"{zone}_setting_temp" for zone in ZONES)
DOORS = tuple(f"{zone}_door" for zone in ZONES)
MODES = (
    "storage_mode",
    "freezing_mode",
    "holiday_mode",
    "smart_mode",
    "energy_saving_mode",
)
FEATURES = ("microcrystal_fresh", "electronic_smell")
EXTRA = ("humidity", "variable_mode")
CORE = set(ACTUAL + SETTINGS + DOORS)
# Keys emitted by the standard 0000 CA Lua protocol. Do not treat a target
# temperature or an energy-report door count as a live measurement.
LUA_KEYS = {
    "refrigeration_real_temperature": "refrigerator_actual_temp",
    "left_variable_real_temperature": "flex_zone_actual_temp",
    "freezing_real_temperature": "freezer_actual_temp",
    "storage_temperature": "refrigerator_setting_temp",
    "left_flexzone_temperature": "flex_zone_setting_temp",
    "freezing_temperature": "freezer_setting_temp",
    "storage_door_state": "refrigerator_door",
    "flexzone_door_state": "flex_zone_door",
    "freezer_door_state": "freezer_door",
    "intelligent_mode": "smart_mode",
    **{key: key for key in ACTUAL + SETTINGS + DOORS + MODES + FEATURES + EXTRA},
}
FLEX_MODES = (
    "none",
    "soft_freezing",
    "zero_fresh",
    "cold_drink",
    "fresh_product",
    "partial_freezing",
    "dry_zone",
    "freeze_warm",
    "freeze",
)
LIMITS = dict(zip(SETTINGS, ((-2, 10), (-30, 20), (-30, -10)), strict=True))
Reading = float | str | bool


@dataclass
class Status:
    """Only validated values from this poll. Diagnostics never contain raw replies."""

    values: dict[str, Reading] = field(default_factory=dict)
    sources: dict[str, str] = field(default_factory=dict)
    queries: dict[str, dict] = field(default_factory=dict)

    def add(self, method, values, info):
        self.queries[method] = {**info, "fields": sorted(values)}
        for key, value in values.items():
            if key not in self.values:
                self.values[key] = value
                self.sources[key] = method


def poll_seconds(target: bool, live: Status, requested: str) -> int:
    """Only accelerate a complete single-query Lua response from the 310A0792."""
    if not target or not live.values:
        return 1800
    if requested in STATUS_POLL_CHOICES and all(
        live.sources.get(key) == "lua" for key in CORE
    ):
        return int(requested)
    return int(DEFAULT_STATUS_POLL)


def valid_value(key, value, unit="celsius"):
    """Normalize one field, rejecting missing, reserved and out-of-range values."""
    if key in ACTUAL + SETTINGS:
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            return None
        try:
            temp = float(value)
        except (ValueError, OverflowError):
            return None
        unit = str(unit).strip().lower()
        if unit in ("°f", "fahrenheit", "f"):
            temp = round((temp - 32) / 1.8, 3)
        elif unit not in ("°c", "celsius", "c"):
            return None
        low, high = LIMITS.get(key, (-40, 50))
        return temp if math.isfinite(temp) and low <= temp <= high else None
    if key in DOORS + MODES + FEATURES:
        if isinstance(value, bool):
            return value
        if isinstance(value, int) and value in (0, 1):
            return bool(value)
        if isinstance(value, str):
            flags = {
                "on": True,
                "off": False,
                "1": True,
                "0": False,
                "true": True,
                "false": False,
            }
            if key in DOORS:
                flags.update(open=True, closed=False, close=False)
            return flags.get(value.strip().lower())
    if isinstance(value, str):
        name = value.strip().lower()
        if key == "humidity" and name in ("high", "low"):
            return name
        if key == "variable_mode" and name.removesuffix("_mode") in FLEX_MODES:
            return name.removesuffix("_mode")
    return None


def _key(name):
    return name.replace("_", "").lower()


_BY_NAME = {**EXTRA_KEYS, **{_key(k): v for k, v in LUA_KEYS.items()}}


def parse_lua(data, appliance_id):
    """Read a single cloud status object. Only follow known response envelopes."""
    info = {"status": "unrecognized"}
    values = {}
    conflict = set()
    unit = "celsius"
    for _ in range(4):
        if isinstance(data, str) and len(data) <= 65536:
            try:
                data = json.loads(data)
            except (ValueError, RecursionError):
                return {}, info
        if not isinstance(data, dict) or len(data) > 512:
            return {}, info
        if any(
            str(data[k]) != str(appliance_id)
            for k in ("applianceCode", "applianceId", "appliance_id")
            if k in data
        ):
            return {}, {"status": "device_mismatch"}
        if any(str(data[k]) != "0" for k in ("code", "retCode") if k in data):
            return {}, {"status": "rejected"}
        unit = data.get("temperature_unit", data.get("temperatureUnit", unit))
        if any(
            isinstance(k, str) and _key(k) in _BY_NAME and _key(k) != "temperatureunit"
            for k in data
        ):
            break
        inner = next(
            (
                data[k]
                for k in ("status", "result", "data", "attributes")
                if isinstance(data.get(k), (dict, str))
                and (isinstance(data[k], dict) or data[k].lstrip().startswith("{"))
            ),
            None,
        )
        if inner is None:
            break
        data = inner
    else:
        return {}, info

    # Unknown names are never copied verbatim into a diagnostics download.
    present = set()
    for name, raw in data.items():
        if not isinstance(name, str) or len(name) > 64:
            continue
        key = _BY_NAME.get(_key(name))
        if not key:
            continue
        present.add(key)
        value = (
            optional_value(key, raw)
            if key.startswith(PREFIX)
            else valid_value(key, raw, unit)
        )
        if value is None:
            continue
        if key in values and values[key] != value:
            conflict.add(key)
        values[key] = value
    for key in conflict:
        values.pop(key)
    info.update(
        status="ok" if values else "unrecognized",
        field_count=len(data),
        rejected_fields=sorted(present - values.keys()),
    )
    return values, info


def parse_ca(frame):
    """Accept a complete, checksummed CA general query reply only."""
    if (
        not isinstance(frame, (bytes, bytearray))
        or len(frame) < 42
        or frame[0] != 0xAA
        or frame[1] != len(frame) - 1
        or frame[2] != 0xCA
        or frame[9:11] != b"\x03\x00"
        or sum(frame[1:]) % 256
    ):
        return {}
    response = MessageCAResponse(frame)
    values = {}
    for key in ACTUAL + SETTINGS + MODES + FEATURES:
        value = valid_value(key, getattr(response, key, None))
        if value is not None:
            values[key] = value
    # The generic parser uses zero for reserved flex setpoint codes.
    if not (1 <= frame[13] <= 29 or 49 <= frame[13] <= 54):
        values.pop("flex_zone_setting_temp", None)
    for key, mask in zip(DOORS, (1, 16, 2), strict=True):
        values[key] = bool(frame[25] & mask)
    if humidity := {0x10: "high", 0x20: "low"}.get(getattr(response, "humidity", None)):
        values["humidity"] = humidity
    if 0 <= frame[15] < len(FLEX_MODES):
        values["variable_mode"] = FLEX_MODES[frame[15]]
    # Preserve other CA observations as optional diagnostics. Use the same
    # names as the Lua result and never turn the raw power bytes into kWh.
    for metric, attr in (
        ("storage_power", "refrigeration_power"),
        ("left_flexzone_power", "l_variable_power"),
        ("right_flexzone_power", "r_variable_power"),
        ("freezing_power", "freezing_power"),
        ("all_refrigeration_power", "all_refrigeration_power"),
        ("cross_peak_electricity", "cross_peak_electricity"),
        ("moisturize_mode", "moisturize_mode"),
        ("preservation_mode", "preservation_mode"),
        ("acme_freezing_mode", "acme_freezing_mode"),
        ("freezing_ice_machine_power", "freezing_ice_machine_power"),
        ("fast_freeze_minute", "fast_freeze_minute"),
        ("fast_cold_minute", "fast_cold_minute"),
        ("is_error", "is_error"),
        ("leach_expire_day", "leach_expire_day"),
        ("right_variable_real_temperature", "right_flex_zone_actual_temp"),
    ):
        key = PREFIX + metric
        value = optional_value(key, getattr(response, attr, None))
        if value is not None:
            values[key] = value
    values["ca_power_consumption_low"] = frame[22]
    values["ca_power_consumption_high"] = frame[23]
    return values


def safe_code(value):
    if type(value) is int and -99999999 <= value <= 99999999:
        return value
    if isinstance(value, str) and re.fullmatch(r"-?[0-9]{1,8}", value):
        return int(value)
    return None
