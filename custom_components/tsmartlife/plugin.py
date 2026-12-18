"""Inspect a model-specific overseas plugin locally. Never execute plugin code."""

import asyncio
import hashlib
import io
import re
import zipfile
import zlib

from yarl import URL

from .client import API_ERRORS, Client, CloudUnavailable, LoginError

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


def _report_references(text, references):
    """Find names near report calls, even when a URL lives in a separate module."""
    for match in REPORT_REFERENCE.finditer(text):
        if len(references) >= 32:
            return
        window = text[max(0, match.start() - 800) : match.end() + 1200]
        names = set()
        for name in REPORT_KEY.findall(window):
            if REPORT_WORD.search(name) and not SENSITIVE.search(name):
                names.add(name)
        if names:
            references.add((match.group(), tuple(sorted(names)[:24])))


def _inspect(text, paths, fields, references):
    text = text.replace(r"\/", "/").replace(r"\u002F", "/").replace(r"\"", '"')
    if not ENERGY.search(text):
        return
    _report_references(text, references)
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
    references = set()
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
                _inspect(content.decode("utf-8", "replace"), paths, fields, references)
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
        "report_references": [
            {"symbol": symbol, "nearby_keys": list(keys)}
            for symbol, keys in sorted(references)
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
