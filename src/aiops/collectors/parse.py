import json
import math
import re
from datetime import datetime
from datetime import timezone as datetime_timezone
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field

from aiops.collectors.models import Event
from aiops.collectors.redact import mask

STAMP = re.compile(
    r"\d{4}[-/]\d\d[-/]\d\d[ T]\d\d:\d\d:\d\d(?:[.,]\d+)?(?:Z|[+-]\d\d(?::?\d\d)?)?"
)
ACCESS_TIME = re.compile(r"\[(\d\d/[A-Za-z]{3}/\d{4}:\d\d:\d\d:\d\d [+-]\d{4})\]")
LEVEL = re.compile(
    r"\b(TRACE|DEBUG|INFO|WARNING|WARN|ERROR|FATAL|CRITICAL|PANIC)\b", re.I
)
HTTP = re.compile(
    r'"(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s+[^"\r\n]+"\s+(\d{3})\b', re.I
)
NPM_HTTP = re.compile(
    r"(?:\[(\d{3})\]\s+\[(\d{3})\]|\]\s+-\s+(\d{3})\s+(\d{3})\s+-)\s+(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\b"
)
NPM_ACCESS = re.compile(
    r"^\[\d{1,2}/[A-Za-z]{3}/\d{4}:[^\]]+\]\s+(?:-\s+(?:\d{3}|-)\s+(?P<pair>\d{3})\s+-\s+|(?P<single>\d{3})\s+-\s+)"
)
LATENCY = re.compile(
    r"\b(?:request_time|response_time|duration)\s*[=:]\s*(\d+(?:\.\d+)?)\s*(ms|s)?\b",
    re.I,
)
CONTINUATION = re.compile(
    r"^(?:\s+|Traceback\b|Caused by:|During handling|[\w.]+(?:Error|Exception):)"
)


ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
REDIS_TIME = re.compile(
    r"^(?:\d+:[A-Z]\s+)?(\d{1,2} [A-Za-z]{3} \d{4} \d\d:\d\d:\d\d(?:\.\d+)?)\s+([.*#-])\s"
)
ERROR_CLASS = re.compile(r"\b(?:[A-Za-z_][\w.]*)(?:Error|Exception):")
FRAME_ERROR = re.compile(r"^\s*[⨯×]")
STACK_TAIL = re.compile(
    r"^\s*(?:[}\]](?:[,;])?\s*$|(?:digest|code|cause|errno|syscall|address|port):)"
)
FASTAPI_LATENCY = re.compile(r"\s-\s(\d+(?:\.\d+)?)(ms|s)\s*$")
API_PERFORMANCE = re.compile(
    r"^(?:\[?(?:TRACE|DEBUG|INFO|WARNING|ERROR|CRITICAL|FATAL)\]?\s*(?:-\s*)?)?"
    r"api_performance\s+"
)
WRAPPED = re.compile(
    r"^\[(?P<stamp>\d{4}[-/]\d{2}[-/]\d{2}[ T]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2}|\s+[+-]\d{4})?)\] ?(?P<body>.*)$"
)


def log_body(line):
    wrapper = WRAPPED.match(line)
    if wrapper:
        return wrapper["body"]
    prefix = re.match(
        r"^\s*" + STAMP.pattern + r"(?:\s+(?:UTC|GMT|KST))?(?:\s+\[\d+\])?\s*(?:-\s*)?",
        line,
    )
    return line[prefix.end() :] if prefix else line


class RequestCounters(BaseModel):
    model_config = ConfigDict(strict=True)
    requests: int = Field(ge=0)
    active: int = Field(ge=0)
    peakActive: int = Field(ge=0)


class NextTraffic(BaseModel):
    image: RequestCounters
    static: RequestCounters
    other: RequestCounters


class GlibcMemory(BaseModel):
    model_config = ConfigDict(strict=True)
    arenas: int = Field(ge=0)
    arenaBytes: int = Field(ge=0)
    freeBytes: int = Field(ge=0)
    usedEstimateBytes: int = Field(ge=0)
    mmapBytes: int = Field(ge=0)


class SmapsMemory(BaseModel):
    model_config = ConfigDict(strict=True)
    rssBytes: int | None = Field(default=None, ge=0)
    anonymousBytes: int | None = Field(default=None, ge=0)
    privateDirtyBytes: int | None = Field(default=None, ge=0)
    swapBytes: int | None = Field(default=None, ge=0)


class NativeMemory(BaseModel):
    allocator: Literal["glibc", "jemalloc"] | None = None
    glibc: GlibcMemory | None = None
    smaps: SmapsMemory | None = None


class NextMemory(BaseModel):
    model_config = ConfigDict(strict=True)
    pid: int = Field(gt=0)
    uptimeSeconds: int = Field(ge=0)
    rss: int = Field(ge=0)
    peakRss: int = Field(ge=0)
    eventLoopP99Ms: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    heapTotal: int = Field(ge=0)
    heapUsed: int = Field(ge=0)
    external: int = Field(ge=0)
    arrayBuffers: int = Field(ge=0)
    majorGcCount: int = Field(ge=0)
    heapUsedAfterMajorGc: int | None = Field(ge=0)
    traffic: NextTraffic
    native: NativeMemory | None = None


def parse_api_performance(payload):
    try:
        data = json.loads(payload)
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    method, route, status = (data.get(key) for key in ("method", "route", "status"))
    if (
        not isinstance(method, str)
        or not re.fullmatch(r"[A-Z]{1,20}", method)
        or not isinstance(route, str)
        or not re.fullmatch(r"/[^\s?#]{0,511}", route)
        or type(status) is not int
        or not 100 <= status < 600
    ):
        return None
    # Keep the API version while applying filesystem path masking to the rest.
    version_prefix = re.match(r"^/api/user/v[1-9]\d?(?=/|$)", route)
    safe_route = version_prefix[0] + mask(route[version_prefix.end():]) if version_prefix else mask(route)
    result = {"method": method, "route": safe_route, "status": status}
    for key in ("response_bytes", "db_queries", "external_calls"):
        value = data.get(key)
        if type(value) is int and 0 <= value < 2**63:
            result[key] = value
    for key in ("duration_ms", "db_ms", "external_ms", "kafka_ms"):
        value = data.get(key)
        if type(value) in (int, float) and 0 <= value <= 1e308:
            result[key] = value
    return result if "duration_ms" in result else None


def timestamp(text: str, timezone: str) -> datetime | None:
    match = STAMP.search(text)
    if match:
        prefix = text[: match.start()]
        # A date inside a URL/error payload is not necessarily the log's event time.
        if not re.fullmatch(r"\s*\[?", prefix) and not re.search(
            r'(?i)(?:timestamp|asctime|time|date)["\x27]?\s*[=:]\s*["\x27]?$', prefix
        ):
            match = None
    try:
        if match:
            value = datetime.fromisoformat(
                match.group().replace("/", "-").replace(",", ".").replace("Z", "+00:00")
            )
            if value.tzinfo:
                return value
            suffix = text[match.end() :]
            offset = re.match(r"\s+([+-]\d{2}:?\d{2})(?=\]|\s|$)", suffix)
            if offset:
                return datetime.fromisoformat(value.isoformat() + offset[1])
            named = re.match(r"\s+(UTC|GMT|KST)\b", suffix)
            zone = (
                datetime_timezone.utc
                if named and named[1] in {"UTC", "GMT"}
                else ZoneInfo(timezone)
            )
            if named and named[1] == "KST":
                zone = ZoneInfo("Asia/Seoul")
            return value.replace(tzinfo=zone)
        match = ACCESS_TIME.search(text)
        if match:
            return datetime.strptime(match[1], "%d/%b/%Y:%H:%M:%S %z")
        match = REDIS_TIME.search(text)
        if match:
            fmt = "%d %b %Y %H:%M:%S.%f" if "." in match[1] else "%d %b %Y %H:%M:%S"
            return datetime.strptime(match[1], fmt).replace(tzinfo=ZoneInfo(timezone))
    except ValueError:
        pass
    return None


def starts_record(line):
    stripped = line.lstrip()
    return bool(
        STAMP.match(stripped.lstrip("["))
        or ACCESS_TIME.match(stripped)
        or REDIS_TIME.match(stripped)
        or (stripped.startswith("{") and STAMP.search(stripped))
    )


def error_context(line):
    line = log_body(line.splitlines()[0])
    return bool(
        FRAME_ERROR.match(line)
        or ERROR_CLASS.search(line)
        or re.search(r"\b(?:ERROR|FATAL|CRITICAL|PANIC)\b", line, re.I)
    )


def normalize(lines, *, service: str, path: str, timezone: str, source_type: str):
    """Group stack trace continuations within a read window; never execute log text."""
    groups = []
    for line, decoding_error in lines:
        line = ANSI.sub("", line)
        if not line.strip():
            continue
        wrapper = WRAPPED.match(line)
        body = log_body(line)
        continuation = CONTINUATION.match(body) or (
            groups and STACK_TAIL.match(body) and error_context(groups[-1][0])
        )
        if wrapper:
            continues_previous = bool(
                groups
                and continuation
                and error_context(groups[-1][0])
                and not LEVEL.match(body.lstrip())
            )
        else:
            continues_previous = bool(
                groups and continuation and not starts_record(line)
            )
        if continues_previous:
            previous, bad, truncated = groups[-1]
            combined = previous + "\n" + line
            groups[-1] = (
                combined[:16384],
                bad or decoding_error,
                truncated or len(combined) > 16384,
            )
        else:
            groups.append((line[:16384], decoding_error, len(line) > 16384))
    for text, decoding_error, truncated in groups:
        meta = {"parse_failed": False, "encoding_error": decoding_error}
        if service == "npm":
            domain = {
                "2": "back.eftlibrary.com",
                "3": "image.eftlibrary.com",
                "4": "eftlibrary.com",
            }
            host = re.match(r"proxy-host-(\d+)_", Path(path).name)
            if host and host[1] in domain:
                meta["domain"] = domain[host[1]]
        first_line = text.splitlines()[0]
        stamp = timestamp(first_line, timezone)
        body = log_body(first_line)
        level_match = LEVEL.search(body)
        level = level_match[1].upper() if level_match else "UNKNOWN"
        if FRAME_ERROR.match(body) or ERROR_CLASS.search(body):
            level = "ERROR"
        memory = service == "nextjs" and body.lstrip().startswith("[next-memory]")
        if memory:
            payload = body.lstrip().removeprefix("[next-memory]")
            try:
                sample = NextMemory.model_validate_json(payload)
                if (sample.majorGcCount == 0) != (sample.heapUsedAfterMajorGc is None):
                    raise ValueError("Inconsistent major GC sample")
                meta["next_memory"] = sample.model_dump()
                level = "INFO"
            except ValueError:
                meta["next_memory_parse_failed"] = True
                level = "UNKNOWN"
        if service == "nextjs" and level == "UNKNOWN":
            if body.lstrip().startswith("⚠"):
                level = "WARNING"
            elif body.lstrip().startswith(("✓", "▲", "$ ")) or re.match(
                r"^\s*-\s+(?:Local|Network):", body
            ):
                level = "INFO"
        if service == "postgresql":
            native = re.match(r"^\s*(LOG|NOTICE|DETAIL|HINT|CONTEXT|STATEMENT):", body)
            if native:
                level = "INFO"
                meta["native_level"] = native[1]
        if service == "airflow_health":
            if re.match(r"^\s*✅\s*\[OK\]", body) or re.match(
                r"^\s*=+\s*Health\b", body
            ):
                level = "INFO"
            elif re.match(r"^\s*(?:❌|🚨|\[(?:FAIL|FAILED|ERROR|UNHEALTHY)\])", body):
                level = "ERROR"
        redis = REDIS_TIME.match(first_line)
        if redis:
            level = {".": "DEBUG", "-": "DEBUG", "*": "INFO", "#": "WARNING"}[redis[2]]
        if level == "WARN":
            level = "WARNING"
        if level == "PANIC":
            level = "FATAL"
        try:
            structured = json.loads(body if WRAPPED.match(first_line) else text)
            if isinstance(structured, dict):
                value = str(
                    structured.get("level", structured.get("levelname", ""))
                ).upper()
                if value in {
                    "TRACE",
                    "DEBUG",
                    "INFO",
                    "WARNING",
                    "ERROR",
                    "FATAL",
                    "CRITICAL",
                }:
                    level = value
        except (ValueError, RecursionError):
            pass
        performance = API_PERFORMANCE.match(body) if service == "fastapi" else None
        if performance:
            parsed = parse_api_performance(body[performance.end():])
            if parsed is not None:
                meta["api_performance"] = parsed
            else:
                meta["api_performance_parse_failed"] = True
        structured_sample = performance or memory
        status = HTTP.search(text) if not structured_sample else None
        npm = NPM_HTTP.search(text) if not structured_sample else None
        npm_access = NPM_ACCESS.match(first_line) if not structured_sample else None
        if status or npm or npm_access:
            code = int(
                (npm_access["pair"] or npm_access["single"])
                if npm_access
                else (status[1] if status else (npm[2] or npm[4]))
            )
            meta["http_status"] = code
            if code >= 500:
                level = "ERROR"
            elif code >= 400:
                level = "WARNING"
            elif level == "UNKNOWN" or npm_access:
                level = "INFO"
        latency = LATENCY.search(first_line) if not structured_sample else None
        trailing_latency = (
            FASTAPI_LATENCY.search(first_line)
            if service == "fastapi" and status
            else None
        )
        if trailing_latency:
            meta["response_time_ms"] = float(trailing_latency[1]) * (
                1000 if trailing_latency[2] == "s" else 1
            )
        if latency:
            meta["response_time_ms"] = float(latency[1]) * (
                1000 if latency[2] == "s" else 1
            )
            if latency[2] is None:
                # Nginx request_time is seconds; ambiguous duration has no invented unit.
                if "request_time" in latency[0]:
                    meta["response_time_ms"] *= 1000
                else:
                    del meta["response_time_ms"]
        if not math.isfinite(meta.get("response_time_ms", 0)):
            meta.pop("response_time_ms", None)
        meta["timestamp_status"] = (
            "parsed"
            if stamp
            else (
                "unrecognized"
                if re.match(
                    r"^\s*\[?(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}[ T]|(?:\d+:[A-Z]\s+)?\d{1,2} [A-Za-z]{3} \d{4}\b|\d\d:\d\d:\d\d)",
                    first_line,
                )
                else "absent"
            )
        )
        meta["level_unrecognized"] = level == "UNKNOWN"
        meta["parse_failed"] = stamp is None or level == "UNKNOWN"
        if truncated:
            meta["message_truncated"] = True
        yield Event(
            event_id="",
            timestamp=stamp,
            service=service,
            source=source_type,
            level=level,
            message=mask(text),
            file=mask(path),
            metadata=meta,
        )
