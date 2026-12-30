"""YDNS API v2 client, narrowly scoped to CNAME records.

No Home Assistant dependencies, so it can be unit tested on its own.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote
import ipaddress
import re

import aiohttp

from .const import API_BASE, MAX_TTL

TIMEOUT = aiohttp.ClientTimeout(total=12)


class ApiError(Exception):
    """Sanitized, machine-readable error; never contains raw response bodies."""

    def __init__(self, code: str, retry_after: int = 0):
        super().__init__(code)
        self.code = code
        self.retry_after = retry_after


def retry_seconds(value: str | None) -> int:
    """Parse a Retry-After header (seconds or HTTP date); at least 60 s, default 15 min."""
    if value:
        try:
            return max(60, int(value))
        except ValueError:
            try:
                dt = parsedate_to_datetime(value)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return max(60, int((dt - datetime.now(timezone.utc)).total_seconds()) + 1)
            except (TypeError, ValueError, OverflowError):
                pass
    return 900


def _dns_name(value: str, *, wildcard: bool = False) -> str:
    """Canonical ASCII DNS name; allows service labels and an optional leading wildcard."""
    if not isinstance(value, str):
        raise ValueError("invalid_name")
    name = value.strip()
    if name.endswith("."):
        name = name[:-1]
    try:
        labels = [label.encode("idna").decode("ascii").lower() for label in name.split(".")]
    except UnicodeError as err:
        raise ValueError("invalid_name") from err
    for i, label in enumerate(labels):
        if wildcard and i == 0 and label == "*":
            continue
        if not re.fullmatch(r"[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?", label):
            raise ValueError("invalid_name")
    result = ".".join(labels)
    if len(result) > 253:
        raise ValueError("invalid_name")
    return result


def owner_name(value: str, zone: str) -> str:
    """Normalize a relative or absolute record name to a FQDN inside the zone."""
    zone = _dns_name(zone)
    value = value.strip()
    if value == "@":
        return zone
    name = _dns_name(value, wildcard=True)
    if value.endswith(".") or name == zone or name.endswith("." + zone):
        if name != zone and not name.endswith("." + zone):
            raise ValueError("outside_zone")
        return name
    return _dns_name(f"{name}.{zone}", wildcard=True)


def target_name(value: str) -> str:
    """Normalize a CNAME target to an absolute hostname; IPs and URLs are rejected."""
    try:
        name = _dns_name(value)
        if "." not in name:
            raise ValueError
        try:
            ipaddress.ip_address(name)
        except ValueError:
            return name + "."
        raise ValueError
    except ValueError as err:
        raise ValueError("invalid_target") from err


def cname_payload(zone: str, name: str, target: str, ttl: int) -> dict:
    """Build a validated API v2 record payload of type CNAME."""
    owner = owner_name(name, zone)
    if owner == _dns_name(zone):
        raise ValueError("apex_forbidden")
    destination = target_name(target)
    if destination.rstrip(".") == owner:
        raise ValueError("cname_loop")
    if isinstance(ttl, bool) or not isinstance(ttl, (int, float)) or not 0 <= ttl <= MAX_TTL or int(ttl) != ttl:
        raise ValueError("invalid_ttl")
    return {"name": owner + ".", "type": "CNAME", "ttl": int(ttl), "content": destination}


@dataclass(frozen=True)
class Zone:
    id: str
    name: str
    role: str
    mode: str

    @property
    def writable(self) -> bool:
        return self.role in ("owner", "editor") and self.mode == "primary"


@dataclass(frozen=True)
class Record:
    id: str
    name: str
    type: str
    ttl: int
    content: str
    updated_at: int
    inactive: bool
    host_id: str | None = None

    @property
    def is_cname(self) -> bool:
        return self.type.upper() == "CNAME"

    def fingerprint(self, zone: str) -> dict:
        return {
            "name": owner_name(self.name, zone), "type": self.type.upper(),
            "ttl": self.ttl, "content": target_name(self.content),
            "updated_at": self.updated_at, "inactive": self.inactive,
            "host_id": self.host_id,
        }


def parse_zone(data: dict) -> Zone:
    try:
        z = Zone(data["id"], _dns_name(data["name"]), data["role"], data["mode"])
        if not all(isinstance(x, str) and x for x in (z.id, z.role, z.mode)):
            raise ValueError
        return z
    except (ValueError, KeyError, TypeError) as err:
        raise ApiError("unexpected_response") from err


def parse_record(data: dict) -> Record:
    try:
        r = Record(data["id"], data["name"], data["type"], data["ttl"], data["content"],
                   data["updated_at"], data["inactive"], data.get("host_id"))
        if not all(isinstance(x, str) and x for x in (r.id, r.name, r.type)) or not isinstance(r.content, str):
            raise ValueError
        if type(r.ttl) is not int or type(r.updated_at) is not int or type(r.inactive) is not bool:
            raise ValueError
        if r.host_id is not None and not isinstance(r.host_id, str):
            raise ValueError
        return r
    except (ValueError, KeyError, TypeError, AttributeError) as err:
        raise ApiError("unexpected_response") from err


_STATUS_CODES = {400: "invalid_request", 401: "invalid_auth", 403: "forbidden",
                 404: "not_found", 409: "conflict", 429: "rate_limited"}


class DnsClient:
    """Bearer-token client for the few v2 endpoints this integration needs."""

    def __init__(self, session, token: str):
        self.session = session
        self.token = (token or "").strip()
        if not self.token or any(c.isspace() for c in self.token):
            raise ApiError("invalid_auth")

    async def _request(self, method, path, status, payload=None):
        kwargs = {"headers": {"Authorization": f"Bearer {self.token}", "Accept": "application/json"},
                  "timeout": TIMEOUT, "allow_redirects": False}
        if payload is not None:
            kwargs["json"] = payload
        try:
            async with self.session.request(method, API_BASE + path, **kwargs) as result:
                if result.status != status:
                    code = _STATUS_CODES.get(
                        result.status, "server_error" if result.status >= 500 else "unexpected_response")
                    retry = retry_seconds(result.headers.get("Retry-After")) if result.status == 429 else 0
                    raise ApiError(code, retry)
                if status == 204:
                    return None
                return await result.json()
        except (aiohttp.ClientError, TimeoutError, ValueError, UnicodeError) as err:
            # Writes are never retried automatically: the server might have committed.
            raise ApiError("connection_error") from err

    @staticmethod
    def _path(zone: str, record: str | None = None):
        # Opaque identifiers only, never names or arbitrary URLs.
        def segment(value):
            if not isinstance(value, str) or not value or value in (".", "..") or "/" in value:
                raise ApiError("unexpected_response")
            return quote(value, safe="")
        path = "/zones/" + segment(zone) + "/records"
        return path if record is None else path + "/" + segment(record)

    async def zones(self) -> list[Zone]:
        data = await self._request("GET", "/zones", 200)
        if not isinstance(data, list):
            raise ApiError("unexpected_response")
        return [parse_zone(row) for row in data]

    async def records(self, zone: str) -> list[Record]:
        data = await self._request("GET", self._path(zone), 200)
        if not isinstance(data, list):
            raise ApiError("unexpected_response")
        return [parse_record(row) for row in data]

    async def create(self, zone: str, payload: dict) -> Record:
        if payload.get("type") != "CNAME":
            raise ApiError("protected")
        return parse_record(await self._request("POST", self._path(zone), 201, payload))

    async def replace(self, zone: str, record: str, payload: dict) -> Record:
        if payload.get("type") != "CNAME":
            raise ApiError("protected")
        return parse_record(await self._request("PUT", self._path(zone, record), 200, payload))

    async def delete(self, zone: str, record: str) -> None:
        await self._request("DELETE", self._path(zone, record), 204)
