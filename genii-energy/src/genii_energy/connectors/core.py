"""What every connector shares: requests with limits and retries, schema checks, provenance and data quality."""

from __future__ import annotations

import ipaddress
import re
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, TypeVar
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

M = TypeVar("M", bound=BaseModel)
Auth = Literal["none", "optional_key", "key"]
Access = Literal["api", "files"]
MAX_BYTES = 40 * 1024 * 1024


class ConnectorError(RuntimeError):
    """The source did not deliver usable data. The message is safe to show and to store."""


class Loose(BaseModel):
    """The part of an answer that is used. Other fields may come and go; a missing or mistyped one is an error."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)


@dataclass
class Points:
    """One time series from a source."""

    key: str
    name: str
    quantity: str
    unit: str
    values: list[tuple[datetime, float | None]]
    region: str = ""
    interval_minutes: int | None = None
    forecast: bool = False
    market: dict[str, str] | None = None
    limits: tuple[float, float] | None = None


@dataclass
class Places:
    """Things with a position, for the map."""

    name: str
    features: list[dict[str, Any]]


@dataclass
class Fetched:
    series: list[Points] = field(default_factory=list)
    places: list[Places] = field(default_factory=list)
    urls: list[str] = field(default_factory=list)
    source_time: datetime | None = None


class Window(BaseModel):
    """The period every time-series feed takes."""

    start: datetime | None = Field(None, title="From")
    end: datetime | None = Field(None, title="Until")

    def period(self, hours: float = 24, ahead: float = 0) -> tuple[datetime, datetime]:
        now = datetime.now(UTC).replace(second=0, microsecond=0)
        end = aware(self.end) or now + timedelta(hours=ahead)
        start = aware(self.start) or end - timedelta(hours=hours)
        if start >= end:
            raise ConnectorError("The period ends before it starts")
        return start, end


def aware(at: datetime | None) -> datetime | None:
    return at if at is None else at.replace(tzinfo=UTC) if at.tzinfo is None else at.astimezone(UTC)


@dataclass(frozen=True)
class Feed:
    key: str
    title: str
    updates: str
    """How often the source publishes, in words"""
    parameters: type[BaseModel]
    fetch: Callable[[Client, Any], Fetched]


@dataclass(frozen=True)
class Connector:
    key: str
    title: str
    operator: str
    home: str
    licence: str
    summary: str
    base: str = ""
    access: Access = "api"
    auth: Auth = "none"
    key_help: str = ""
    per_minute: int = 30
    options: dict[str, str] = field(default_factory=dict)
    """Settings of the organisation, name to explanation."""
    apply_key: Callable[[httpx.Request, str], None] | None = None
    test: Callable[[Client], str] | None = None
    feeds: tuple[Feed, ...] = ()

    def feed(self, key: str) -> Feed:
        for f in self.feeds:
            if f.key == key:
                return f
        raise ConnectorError(f"{self.title} has no feed '{key}'")


class _Limiter:
    """Spaces requests so that a source sees no more than its limit, across all users of this process."""

    def __init__(self) -> None:
        self._next: dict[str, float] = {}
        self._lock = threading.Lock()

    def wait(self, key: str, per_minute: int) -> None:
        with self._lock:
            now = time.monotonic()
            at = max(now, self._next.get(key, 0.0))
            self._next[key] = at + 60.0 / per_minute
        if at > now:
            time.sleep(at - now)


LIMITER = _Limiter()


class Client:
    """HTTP for one connector: spacing, retries, size limit, and a record of what was asked without the key."""

    RETRY = (429, 500, 502, 503, 504)

    def __init__(self, connector: Connector, credential: str | None = None, options: dict[str, Any] | None = None, timeout: float = 30.0, transport: httpx.BaseTransport | None = None, private: bool = False) -> None:
        self.connector, self.credential, self.options = connector, credential, options or {}
        self.urls: list[str] = []
        self.fixed = transport is not None
        self.private = private
        self._http = httpx.Client(timeout=timeout, transport=transport, follow_redirects=False, headers={"User-Agent": "genii-energy", "Accept": "application/json, text/csv, application/xml"})

    def __enter__(self) -> Client:
        return self

    def __exit__(self, *_: object) -> None:
        self._http.close()

    def _clean(self, url: str) -> str:
        if self.credential:
            url = url.replace(self.credential, "***")
        return re.sub(r"(?i)((?:key|token)=)[^&]+", r"\1***", url)

    def request(self, method: str, path: str, **kw: Any) -> httpx.Response:
        c = self.connector
        if c.auth == "key" and not self.credential:
            raise ConnectorError(f"{c.title} needs a key. {c.key_help}")
        url = path if path.startswith("https://") else f"{(self.options.get('base') or c.base).rstrip('/')}/{path.lstrip('/')}"
        if not self.private:
            public_only(url, self.fixed)
        why = ""
        for attempt in range(3):
            if not self.fixed:
                LIMITER.wait(c.key, c.per_minute)
            request = self._http.build_request(method, url, **kw)
            if self.credential and c.apply_key:
                c.apply_key(request, self.credential)
            shown = self._clean(str(request.url))
            try:
                reply = self._http.send(request, stream=True)
                body = b""
                for part in reply.iter_bytes():
                    body += part
                    if len(body) > MAX_BYTES:
                        reply.close()
                        raise ConnectorError(f"{c.title} sent more than {MAX_BYTES // 2**20} MB")
                reply.close()
            except httpx.TimeoutException:
                why = f"{c.title} did not answer in time"
            except httpx.HTTPError as e:
                why = f"{c.title} cannot be reached ({type(e).__name__})"
            else:
                if reply.status_code < 300:
                    self.urls.append(shown)
                    return httpx.Response(reply.status_code, headers={k: v for k, v in reply.headers.items() if k.lower() not in ("content-encoding", "content-length")}, content=body, request=request)
                if reply.status_code in (401, 403):
                    raise ConnectorError(f"{c.title} refused the request (status {reply.status_code}). {c.key_help or 'Check the key and the terms of access.'}")
                why = f"{c.title} answered with status {reply.status_code}"
                if reply.status_code not in self.RETRY:
                    raise ConnectorError(why)
                if (wait := reply.headers.get("Retry-After", "")).isdigit() and int(wait) > 30:
                    raise ConnectorError(f"{why}. It asks to wait {wait} seconds")
            if attempt < 2 and not self.fixed:
                time.sleep(1.5 * 2**attempt)
        raise ConnectorError(why)

    def json(self, path: str, shape: type[M], params: dict[str, Any] | None = None) -> M:
        reply = self.request("GET", path, params=params)
        try:
            return shape.model_validate_json(reply.content)
        except ValidationError as e:
            first = e.errors()[0]
            where = ".".join(str(x) for x in first["loc"]) or "the document"
            raise ConnectorError(f"The answer of {self.connector.title} does not have the expected form: {where}: {first['msg']}") from None

    def text(self, path: str, params: dict[str, Any] | None = None) -> str:
        return self.request("GET", path, params=params).text


def public_only(url: str, fixed: bool = False) -> None:
    """Refuse addresses inside the network: an address in a form must not become a way into the server's surroundings."""
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise ConnectorError("Only https addresses are allowed")
    try:
        addresses = [parts.hostname] if _is_ip(parts.hostname) else [] if fixed else [str(x[4][0]) for x in socket.getaddrinfo(parts.hostname, 443, proto=socket.IPPROTO_TCP)]
    except OSError:
        return  # Behind a proxy names may not resolve here; the request itself will tell.
    if any(not ipaddress.ip_address(a).is_global for a in addresses):
        raise ConnectorError("Addresses inside a private network are not allowed")


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


# --- Quality ---


def assess(p: Points, now: datetime | None = None) -> dict[str, Any]:
    """Gaps, duplicates, impossible values and age of a series."""
    now = now or datetime.now(UTC)
    times = [t for t, _ in p.values]
    out: dict[str, Any] = {"points": len(times), "duplicates": len(times) - len(set(times)), "empty": sum(v is None for _, v in p.values)}
    if p.limits:
        lo, hi = p.limits
        out["out_of_range"] = sum(v is not None and not lo <= v <= hi for _, v in p.values)
    if times:
        first, last = min(times), max(times)
        out["first"], out["last"] = first.isoformat(), last.isoformat()
        if p.interval_minutes and len(times) > 1:
            expected = round((last - first).total_seconds() / 60 / p.interval_minutes) + 1
            out["expected"], out["missing"] = expected, max(0, expected - len(set(times)))
        if not p.forecast:
            out["age_minutes"] = round((now - last).total_seconds() / 60)
    bad = out["empty"] + out.get("missing", 0) + out.get("out_of_range", 0)
    out["score"] = round(100 * (1 - bad / max(1, out.get("expected", len(times)))), 1) if times else 0.0
    return out


def mode_of(p: Points, now: datetime | None = None) -> Literal["live", "historical", "simulation"]:
    """`live` only while the newest value is recent. A published forecast is a calculation, so it is never live."""
    if p.forecast:
        return "simulation"
    now = now or datetime.now(UTC)
    if not p.values:
        return "historical"
    fresh = timedelta(minutes=max(90, 3 * (p.interval_minutes or 30)))
    return "live" if now - max(t for t, _ in p.values) <= fresh else "historical"


def graded(p: Points) -> list[tuple[datetime, float | None, str]]:
    lo, hi = p.limits or (float("-inf"), float("inf"))
    return [(t, v, "missing" if v is None else "good" if lo <= v <= hi else "out_of_range") for t, v in p.values]
