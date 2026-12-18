"""Inspect a model-specific overseas plugin locally. Never execute plugin code."""

import asyncio
import hashlib
import io
import re
import zipfile
import zlib
from dataclasses import dataclass, field

from yarl import URL

from .client import API_ERRORS, Client, CloudUnavailable, LoginError
from .period import call_argument, period_hints
from .status import LUA_KEYS
from .telemetry import FLAGS, SCALARS

STATUS_WORDS = (
    set(LUA_KEYS)
    | FLAGS
    | SCALARS
    | {
        "luaQuery",
        "getDeviceStatus",
        "getApplianceStatus",
        "doorOpenTime",
        "doorOpenCount",
    }
)
SYMBOL = re.compile(r"\b[a-zA-Z_][a-zA-Z_0-9]{2,56}\b")

MAX_ARCHIVE = 24 * 1024 * 1024
MAX_TEXT = 48 * 1024 * 1024
VENDORS = (
    "appsmb.com",
    "midea.com",
    "toshiba-lifestyle.com",
    "midea.net",
    "midea.com.cn",
    "msmartlife.com",
    "msmartlife.net",
    "smartmidea.net",
)
ENERGY = re.compile(
    r"energy|electric|elecStat|elecReport|queryElec|powerconsum|consum|kwh|powerstat|powerreport|powerusage|powercost|powerdata|dianliang|耗电|电量|能耗|điện tiêu thụ",
    re.IGNORECASE,
)
PATH = re.compile(
    r"""(?<=[\x22'/=\x60])/?[a-zA-Z0-9_-]{1,40}(?:/[a-zA-Z0-9_.-]{1,48}){1,9}(?=[\x22'?\x60])"""
)
FIELD = re.compile(
    r"""(?<![A-Za-z0-9_])[a-zA-Z_][a-zA-Z0-9_]{2,55}(?=\s*[\x22']?\s*[:(,}\]])"""
)
SENSITIVE = re.compile(
    r"token|secret|passw|login|auth|cookie|session|account|credential|[0-9]{6}|[a-f0-9]{16}",
    re.IGNORECASE,
)
PARAM = re.compile(
    r"^(?:applianceId|deviceId|type|date|startDate|endDate|queryType|startTime|endTime|reportType|timeType|unit|month|year|week|day|granularity|period|timezone)$",
    re.IGNORECASE,
)


REPORT_REFERENCE = re.compile(
    r"\b(?:getEnergyStatisticsRep|getEnergyStatInfo|energyStatApi|energyReportInfo|statEnergyUsed)\b"
)
REPORT_KEY = re.compile(r"""(?<![\w$])([a-zA-Z][a-zA-Z0-9_]{1,40})['"]?\s*:\s*""")
REPORT_WORD = re.compile(
    r"appliance|device|statistic|energy|consum|electric|power|date|time|period|type|unit|day|month|year|week|range|start|end|zone|dimension|granularity|report|cycle|locale|lang|page|params|query|^msg$",
    re.IGNORECASE,
)


REPORT_OBJECT = re.compile(r"\{([^{}]{1,900})\}")
PROPERTY = re.compile(
    r"""(?:^|,)\s*['"]?([a-zA-Z_][a-zA-Z0-9_]{0,39})['"]?\s*(?::\s*([^,]*)|(?=,|$))"""
)
PERIOD_KEY = re.compile(
    r"(?:(?:stat|report|date|query|time)?type|day|week|month|year|period|cycle)",
    re.IGNORECASE,
)
PERIOD_LITERAL = re.compile(
    r"""(['"])(day|week|month|year|daily|weekly|monthly|yearly|[0-9])\1""",
    re.IGNORECASE,
)
DATE_LITERAL = re.compile(r"""['"]((?:yyyy|YYYY)(?:[-/]?MM(?:[-/]?(?:dd|DD))?)?)['"]""")
DEVICE_KEYS = {"applianceid", "appliancecode", "deviceid"}
REPORT_CALL = re.compile(
    r"\b(getEnergyStatInfo|energyStatApi|getEnergyStatisticsRep)\s*\)?\s*\(\s*"
)


def _call_site(window, obj, symbol):
    """Also recognize a local object passed as the first argument by name."""
    prefix = window[max(0, obj.start() - 90) : obj.start()]
    if direct := next(
        (m for m in REPORT_CALL.finditer(prefix) if m.end() == len(prefix)), None
    ):
        return direct[1], "argument"
    assignment = re.search(r"(?<![\w$.])([A-Za-z_$][\w$]{0,39})\s*=\s*$", prefix)
    if assignment:
        tail = window[obj.end() : obj.end() + 350]
        name = re.escape(assignment[1])
        for call in REPORT_CALL.finditer(tail):
            if re.match(name + r"\s*[,)]", tail[call.end() :]) and not re.search(
                r"(?<![\w$])" + name + r"\s*=", tail[: call.start()]
            ):
                return call[1], "variable_candidate"
    return symbol, "nearby"


def _property_kind(name, value):
    """Restrict literal output to short period enums and known date masks."""
    if value is None:
        return "shorthand"
    value = value.strip()
    if PERIOD_KEY.fullmatch(name):
        if match := PERIOD_LITERAL.fullmatch(value):
            return "string:" + match[2]
        if re.fullmatch("[0-9]", value):
            return "number:" + value
    if "date" in name.lower() and (match := DATE_LITERAL.fullmatch(value)):
        return "mask:" + match[1]
    if value.startswith(("'", '"', chr(96))):
        return "string"
    if value.isdecimal():
        return "number"
    return "expression"


def _report_objects(text, match, objects, expressions):
    """Collect flat object candidates, keeping nearby unrelated keys separate.

    This is a bounded heuristic for minified JS, not a JS parser. Never use
    recovered symbols or values to construct requests.
    """
    start = max(0, match.start() - 1500)
    window = text[start : match.end() + 1500]
    symbol = match.group()
    for obj in REPORT_OBJECT.finditer(window):
        if len(objects) >= 32:
            return
        props = {}
        for name, value in PROPERTY.findall(obj[1]):
            if (
                REPORT_WORD.search(name)
                or PARAM.fullmatch(name)
                or name in {"format", "mode"}
            ) and not SENSITIVE.search(name):
                props[name] = _property_kind(name, value or None)
        keys = {key.lower() for key in props}
        if not (
            keys & DEVICE_KEYS
            or len(keys & {"day", "week", "month", "year"}) >= 2
            or any(PERIOD_KEY.fullmatch(key) for key in keys)
        ):
            continue
        target, relation = _call_site(window, obj, symbol)
        if (
            relation != "nearby"
            and keys & DEVICE_KEYS
            and "type" in keys
            and len(expressions) < 10
        ):
            hints = period_hints(text, start, obj, target, relation)
            if hints and hints not in expressions:
                expressions.append(hints)
        if (
            relation != "nearby"
            or keys & DEVICE_KEYS
            or len(keys) > 1
            or any(kind.startswith(("number:", "string:")) for kind in props.values())
        ):
            objects.add(
                (
                    target,
                    relation,
                    tuple(sorted(props.items())[:20]),
                )
            )


@dataclass
class _ReportHints:
    status_fields: set = field(default_factory=set)
    references: set = field(default_factory=set)
    objects: set = field(default_factory=set)
    expressions: list = field(default_factory=list)
    calls: set = field(default_factory=set)


def _report_references(text, hints):
    """Find names near report calls, even when a URL lives in a separate module."""
    for index, match in enumerate(REPORT_REFERENCE.finditer(text)):
        if index >= 96:
            return
        if match.group() != "energyReportInfo":
            if (
                len(hints.calls) < 16
                and (call := REPORT_CALL.match(text, match.start()))
                and (arg := call_argument(text, call.end()))
            ):
                hints.calls.add((call[1], arg))
            _report_objects(
                text,
                match,
                hints.objects,
                hints.expressions,
            )
        if len(hints.references) >= 32:
            continue
        window = text[max(0, match.start() - 800) : match.end() + 1200]
        names = set()
        for name in REPORT_KEY.findall(window):
            if REPORT_WORD.search(name) and not SENSITIVE.search(name):
                names.add(name)
        if names:
            hints.references.add((match.group(), tuple(sorted(names)[:24])))


def _inspect(text, paths, fields, hints):
    if text:
        hints.status_fields.update(
            m[0] for m in SYMBOL.finditer(text) if m[0] in STATUS_WORDS
        )
    text = text.replace(r"\/", "/").replace(r"\u002F", "/").replace(r"\"", '"')
    if not ENERGY.search(text):
        return
    _report_references(text, hints)
    for match in PATH.finditer(text):
        path = match.group()
        if SENSITIVE.search(path) or path.lower().endswith(
            (".png", ".jpg", ".js", ".css", ".svg", ".html", ".json")
        ):
            continue
        context = text[max(0, match.start() - 320) : match.end() + 460]
        if not ENERGY.search(context):
            continue
        if not ENERGY.search(path) and not re.search(
            r"/(?:api|v\d+|report|data|statistics)(?:/|$)", path, re.IGNORECASE
        ):
            continue
        if path not in paths and len(paths) >= 45:
            continue
        names = paths.setdefault(path, set())
        names.update(name for name in FIELD.findall(context) if PARAM.fullmatch(name))
    for match in FIELD.finditer(text):
        name = match.group()
        if len(fields) < 60 and ENERGY.search(name) and not SENSITIVE.search(name):
            fields.add(name)


def inspect_plugin(blob: bytes) -> dict:
    """Bound decompression and return symbols only, even for a malformed ZIP."""
    if not blob or len(blob) > MAX_ARCHIVE:
        return {"status": "invalid_size"}
    result = {"sha256": hashlib.sha256(blob).hexdigest(), "bytes": len(blob)}
    paths, fields = {}, set()
    hints = _ReportHints()
    count, remaining = 0, MAX_TEXT
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as package:
            if len(package.filelist) > 4096:
                return {**result, "status": "too_many_files"}
            for member in package.infolist():
                if not member.filename.lower().endswith(
                    (
                        ".js",
                        ".jsbundle",
                        ".bundle",
                        ".html",
                        ".json",
                        ".lua",
                        ".mjs",
                        ".weex",
                    )
                ):
                    continue
                if member.file_size > remaining:
                    return {**result, "status": "text_limit"}
                with package.open(member) as file:
                    content = file.read(remaining + 1)
                remaining -= len(content)
                if remaining < 0:
                    return {**result, "status": "text_limit"}
                _inspect(
                    content.decode("utf-8", "replace"),
                    paths,
                    fields,
                    hints,
                )
                count += 1
    except (
        zipfile.BadZipFile,
        RuntimeError,
        ValueError,
        OSError,
        EOFError,
        zlib.error,
    ):
        return {**result, "status": "unreadable_archive"}
    return {
        **result,
        "status": "candidates" if paths or fields else "no_matches",
        "files_checked": count,
        "paths": [
            {"path": p, "nearby_parameters": sorted(paths[p])}
            for p in sorted(paths, key=lambda p: (not bool(ENERGY.search(p)), p))
        ],
        "energy_names": sorted(fields),
        "status_symbols": sorted(hints.status_fields),
        "report_expressions": hints.expressions,
        "report_calls": [
            {"symbol": key, "first_argument": value}
            for key, value in sorted(hints.calls)
        ],
        "report_objects": [
            {"symbol": symbol, "relation": relation, "fields": dict(props)}
            for symbol, relation, props in sorted(hints.objects)
        ],
        "report_references": [
            {"symbol": symbol, "nearby_keys": list(keys)}
            for symbol, keys in sorted(hints.references)
        ],
    }


async def analyze(client: Client, appliance_id: int, session, run_local) -> dict:
    """Reuse the authenticated model lookup from midea-lan 2026.12.0.

    The library's download_plugin writes to a server-supplied filename and
    has no size limit. Use the same metadata call and stream into memory.
    """
    stage = "account"
    try:
        async with asyncio.timeout(90):
            fridge = (await client.discover()).get(appliance_id)
            if fridge is None or not re.fullmatch("[A-Za-z0-9]{8}", fridge.model):
                return {"status": "model_unavailable"}
            stage = "metadata"
            cloud = client.cloud
            data = cloud._make_general_data()
            data.update(
                {
                    "clientVersion": "0",
                    "applianceList": [
                        {
                            "appModel": fridge.model,
                            "appType": "0xca",
                            "modelNumber": "0",
                        }
                    ],
                }
            )
            meta = await cloud._api_request(
                endpoint="/v1/plugin/update/overseas/get", data=data
            )
            if not meta or not meta.get("result"):
                return {"status": "no_plugin", "metadata_code": cloud.last_api_code}
            matches = [
                item
                for item in meta["result"]
                if isinstance(item, dict)
                and item.get("appModel", fridge.model) == fridge.model
            ]
            if len(matches) != 1 or not isinstance(matches[0].get("url"), str):
                return {"status": "ambiguous_metadata"}
            url = URL(matches[0]["url"], encoded=True)
            host = (url.raw_host or "").lower()
            reason = None
            if url.scheme != "https":
                reason = "scheme"
            elif url.port != 443:
                reason = "port"
            elif url.user is not None or url.password is not None:
                reason = "userinfo"
            elif not any(host == v or host.endswith("." + v) for v in VENDORS):
                reason = "domain"
            if reason:
                suffix = ".".join(host.lower().split(".")[-2:])
                return {
                    "status": "untrusted_download",
                    "reason": reason,
                    "domain_suffix": suffix
                    if re.fullmatch(r"[a-z-]{2,30}\.[a-z]{2,12}", suffix)
                    else None,
                    "scheme": url.scheme
                    if url.scheme in {"http", "https"}
                    else "other",
                }
            stage = "download"
            async with session.get(url, allow_redirects=False, timeout=35) as response:
                if response.status != 200:
                    return {"status": "download_failed", "http_status": response.status}
                if response.content_length and response.content_length > MAX_ARCHIVE:
                    return {"status": "invalid_size"}
                blob = bytearray()
                async for chunk in response.content.iter_chunked(65536):
                    if len(blob) + len(chunk) > MAX_ARCHIVE:
                        return {"status": "invalid_size"}
                    blob.extend(chunk)
    except (CloudUnavailable, LoginError, *API_ERRORS):
        return {"status": stage + "_failed"}
    return await run_local(inspect_plugin, bytes(blob))
