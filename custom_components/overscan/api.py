"""Client for the local API of the Overscan TV service.

The TV answers HTTP on port 8765, every endpoint under ``/v1``:

- ``GET /v1/status`` needs no key and reads the sync state.
- ``POST /v1/register`` exchanges the code shown on the TV, under
  Settings -> External access, and a device name for an API key.
- ``POST /v1/start`` and ``POST /v1/stop`` need HTTP Digest authentication
  (RFC 7616, SHA-256, qop=auth) with the name as the username and the key as
  the password, so the key never crosses the network.
- ``GET /v1/settings`` and ``POST /v1/settings/{field}/{value}`` read and
  change the picture settings and the room, with the same signing. The whole
  change is in the signed path; there is no body.
- ``POST /v1/art-mode/{on|off|unknown}`` reports Art Mode from another
  sensor, when the TV's Art Mode setting is Pause via API.

The port is open only while a device is registered or External access is open
on the TV.

This module has no Home Assistant imports so it can be tested on its own.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import hashlib
import json
import re
import secrets
from typing import Any

import aiohttp
from yarl import URL

DEFAULT_PORT = 8765
API_PREFIX = "/v1"
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=10)
NAME_MAX_LENGTH = 64

# A nonce accepts each request counter once; a few retries cover a nonce that
# expired or a counter that arrived out of order.
_MAX_SIGN_ATTEMPTS = 3

_PATH_SEGMENT = re.compile(r"[A-Za-z0-9_.-]+")
_CHALLENGE_PARAM = re.compile(r'([A-Za-z][\w-]*)\s*=\s*(?:"((?:[^"\\]|\\.)*)"|([^\s,]+))')


class OverscanError(Exception):
    """Base error; the message is safe to show."""


class OverscanConnectionError(OverscanError):
    """The TV could not be reached or did not answer in time."""


class OverscanResponseError(OverscanError):
    """Something answered, but not as the Overscan API does."""


class OverscanCodeError(OverscanError):
    """The pairing code is wrong, or the External access page is not open."""


class OverscanNameError(OverscanError):
    """The TV refused the device name."""

    def __init__(self, message: str, *, taken: bool) -> None:
        super().__init__(message)
        self.taken = taken


class OverscanAuthError(OverscanError):
    """The TV does not know this username and key, for example after Forget devices."""


class OverscanRefusedError(OverscanError):
    """Sync cannot change now: setup isn't finished, no room is chosen, or no capture."""


class OverscanScreenOffError(OverscanRefusedError):
    """The TV refused /v1/start because its screen is off."""


# The 409 message /v1/start gives while the screen is off (ServiceApp.SetSyncFromApi).
_SCREEN_OFF_MESSAGE = "the TV screen is off"

SCREEN_ON = "on"
SCREEN_DIM = "dim"
SCREEN_OFF = "off"
SCREEN_STATES = (SCREEN_ON, SCREEN_DIM, SCREEN_OFF)

# Sync is switched on but waits, with the lights released, until the menu opens
# or /v1/start is sent: after the screen turned off, or when the service started.
STATE_STANDBY = "standby"

# Settings changed with POST /v1/settings/{field}/{value}.
SETTING_BRIGHTNESS = "brightness"
SETTING_COLOUR_MODE = "colour_mode"
SETTING_RESPONSE_MODE = "response_mode"
SETTING_AREA = "area_id"

# The room list in /v1/settings: ready to use, being read, or unreadable.
AREAS_READY = "ready"

# Art Mode settings on the TV: Keep syncing, Pause on TV, Pause via API.
ART_MODE_POLICIES = ("sync", "tv", "external")
# Pause via API: the TV holds sync until a paired device reports that artwork
# has ended, at startup and after each time the screen was off.
ART_MODE_EXTERNAL = "external"
ART_MODE_READINGS = ("on", "off", "unknown")


@dataclass(frozen=True, slots=True)
class OverscanArea:
    """An Entertainment area on the bridge. Names can repeat; IDs can't."""

    id: str
    name: str


@dataclass(frozen=True, slots=True)
class OverscanSettings:
    """The reply to ``GET /v1/settings``."""

    brightness: str | None
    colour_mode: str | None
    response_mode: str | None
    area_id: str | None
    areas: tuple[OverscanArea, ...]
    areas_state: str | None
    choices: dict[str, tuple[str, ...]]
    resume_on_wake: bool | None
    art_mode_policy: str | None
    # on or off; None while the TV has no reading ("unknown").
    art_mode: str | None
    art_seen: bool | None
    art_paused: bool | None
    raw: dict[str, Any]

    @classmethod
    def from_json(cls, data: Any) -> OverscanSettings:
        """Read a settings reply; raise OverscanResponseError when it isn't one."""
        if not isinstance(data, dict):
            raise OverscanResponseError("The TV's settings reply was not a JSON object")
        areas = tuple(
            OverscanArea(area["id"], area["name"])
            for area in data.get("areas") or ()
            if isinstance(area, dict) and isinstance(area.get("id"), str) and isinstance(area.get("name"), str)
        )
        raw_choices = data.get("choices") if isinstance(data.get("choices"), dict) else {}
        choices = {
            field: tuple(value for value in values if isinstance(value, str))
            for field, values in raw_choices.items()
            if isinstance(values, list)
        }
        return cls(
            brightness=_text(data.get("brightness")),
            colour_mode=_text(data.get("colour_mode")),
            response_mode=_text(data.get("response_mode")),
            area_id=_text(data.get("area_id")),
            areas=areas,
            areas_state=_text(data.get("areas_state")),
            choices=choices,
            resume_on_wake=_flag(data.get("resume_on_wake")),
            art_mode_policy=_text(data.get("art_mode_policy")),
            art_mode=data.get("art_mode") if data.get("art_mode") in ("on", "off") else None,
            art_seen=_flag(data.get("art_seen")),
            art_paused=_flag(data.get("art_paused")),
            raw=data,
        )


@dataclass(frozen=True, slots=True)
class OverscanStatus:
    """The reply to ``GET /v1/status``."""

    state: str
    enabled: bool
    receiving: bool
    area: str | None
    # on, dim or off; None when the TV doesn't report it ("unknown").
    screen: str | None
    version: str | None
    service_uptime_seconds: int | None
    raw: dict[str, Any]

    @classmethod
    def from_json(cls, data: Any) -> OverscanStatus:
        """Read a status reply; raise OverscanResponseError when it isn't Overscan's."""
        if not isinstance(data, dict) or data.get("app") != "Overscan" or not isinstance(data.get("state"), str):
            raise OverscanResponseError("The device did not answer like Overscan")
        return cls(
            state=data["state"],
            enabled=data.get("enabled") is True,
            receiving=data.get("receiving") is True,
            area=_text(data.get("area")),
            screen=data.get("screen") if data.get("screen") in SCREEN_STATES else None,
            version=_text(data.get("version")),
            service_uptime_seconds=_whole(data.get("service_uptime_seconds")),
            raw=data,
        )

    @property
    def syncing(self) -> bool:
        """Sync is on and not waiting in standby."""
        return self.enabled and self.state != STATE_STANDBY


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _flag(value: Any) -> bool | None:
    return value if isinstance(value, bool) else None


def _whole(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value)


def normalize_code(code: str) -> str:
    """The code without spaces or dashes; the TV ignores case."""
    return re.sub(r"[\s-]", "", code).upper()


def valid_name(name: str) -> bool:
    """Whether the TV accepts ``name`` as a username: 1 to 64 printable ASCII, no ``"``, ``\\`` or ``:``."""
    return 0 < len(name) <= NAME_MAX_LENGTH and all(" " <= c <= "~" and c not in '"\\:' for c in name)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def digest_response(
    username: str, realm: str, password: str, method: str, uri: str, nonce: str, nc: str, cnonce: str
) -> str:
    """The Digest ``response`` for SHA-256 and qop="auth" (RFC 7616 section 3.4.1)."""
    ha1 = _sha256(f"{username}:{realm}:{password}")
    ha2 = _sha256(f"{method}:{uri}")
    return _sha256(f"{ha1}:{nonce}:{nc}:{cnonce}:auth:{ha2}")


def parse_challenge(header: str | None) -> dict[str, str] | None:
    """The parameters of a ``WWW-Authenticate: Digest ...`` header, names lower-cased."""
    if not header or header[:7].lower() != "digest ":
        return None
    params: dict[str, str] = {}
    for match in _CHALLENGE_PARAM.finditer(header[7:]):
        quoted = match.group(2)
        value = re.sub(r"\\(.)", r"\1", quoted) if quoted is not None else match.group(3)
        params[match.group(1).lower()] = value
    return params


def _quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


class OverscanClient:
    """Talks to one TV. Share one aiohttp session; the TV closes each connection."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str,
        port: int = DEFAULT_PORT,
        username: str | None = None,
        api_key: str | None = None,
    ) -> None:
        self._session = session
        self._host = host
        self._port = port
        self._username = username
        self._api_key = api_key
        self._lock = asyncio.Lock()
        # Reused between requests so most signed requests need one round trip.
        self._realm: str | None = None
        self._nonce: str | None = None
        self._nc = 0

    @property
    def host(self) -> str:
        return self._host

    async def get_status(self) -> OverscanStatus:
        """Read the sync state. Needs no key."""
        status, data, _ = await self._request("GET", f"{API_PREFIX}/status")
        if status != 200:
            raise OverscanResponseError(f"The TV answered {API_PREFIX}/status with HTTP {status}")
        return OverscanStatus.from_json(data)

    async def register(self, code: str, name: str) -> tuple[str, str]:
        """Pair with the code shown on the TV. Returns the username and API key."""
        status, data, _ = await self._request(
            "POST", f"{API_PREFIX}/register", json_body={"code": normalize_code(code), "name": name}
        )
        message = _error_message(data)
        if status == 200:
            username, key = (data.get("username"), data.get("api_key")) if isinstance(data, dict) else (None, None)
            if not isinstance(username, str) or not isinstance(key, str) or not username or not key:
                raise OverscanResponseError("The TV's registration reply had no username or key")
            return username, key
        if status == 403:
            raise OverscanCodeError(message or "Wrong or expired code")
        if status == 400:
            raise OverscanNameError(message or "The TV refused the name", taken="already registered" in (message or ""))
        raise OverscanError(message or f"The TV answered {API_PREFIX}/register with HTTP {status}")

    async def start(self) -> None:
        """Turn sync on; this also ends a standby."""
        await self._set_sync(True)

    async def stop(self) -> None:
        """Turn sync off."""
        await self._set_sync(False)

    async def get_settings(self) -> OverscanSettings:
        """Read the settings, the rooms and Art Mode. Needs the key."""
        path = f"{API_PREFIX}/settings"
        status, data = await self._signed("GET", path)
        if status != 200:
            raise _command_error(path, status, data)
        return OverscanSettings.from_json(data)

    async def set_setting(self, field: str, value: str) -> bool:
        """Change one setting. Returns whether the TV could also save it."""
        # The path is signed as sent, so it must need no percent-encoding.
        if not _PATH_SEGMENT.fullmatch(field) or not _PATH_SEGMENT.fullmatch(value):
            raise OverscanError(f"Invalid setting {field!r} or value {value!r}")
        path = f"{API_PREFIX}/settings/{field}/{value}"
        status, data = await self._signed("POST", path)
        if status != 200:
            raise _command_error(path, status, data)
        return not isinstance(data, dict) or data.get("saved") is not False

    async def report_art_mode(self, reading: str) -> bool:
        """Report artwork on or off, for Pause via API. Returns whether sync is now held."""
        if reading not in ART_MODE_READINGS:
            raise OverscanError(f"Invalid Art Mode reading {reading!r}")
        path = f"{API_PREFIX}/art-mode/{reading}"
        status, data = await self._signed("POST", path)
        if status != 200:
            # 409 while the screen is off or another Art Mode setting is chosen.
            raise _command_error(path, status, data)
        return isinstance(data, dict) and data.get("art_paused") is True

    async def _set_sync(self, enabled: bool) -> None:
        path = f"{API_PREFIX}/{'start' if enabled else 'stop'}"
        status, data = await self._signed("POST", path)
        message = _error_message(data)
        if status == 200:
            return
        if status == 409 and enabled and message and message.strip().lower() == _SCREEN_OFF_MESSAGE.lower():
            raise OverscanScreenOffError(message)
        raise _command_error(path, status, data)

    async def _signed(self, method: str, path: str) -> tuple[int, Any]:
        if not self._username or not self._api_key:
            raise OverscanAuthError("This TV has not been paired")
        async with self._lock:
            for _ in range(_MAX_SIGN_ATTEMPTS):
                signed = self._nonce is not None
                headers = {"Authorization": self._authorization(method, path)} if signed else {}
                status, data, response_headers = await self._request(method, path, headers=headers)
                if status != 401:
                    return status, data
                challenge = parse_challenge(response_headers.get("WWW-Authenticate"))
                if (
                    challenge is None
                    or "nonce" not in challenge
                    or challenge.get("algorithm", "MD5").upper() != "SHA-256"
                    or "auth" not in challenge.get("qop", "").split(",")
                ):
                    raise OverscanResponseError("The TV asked for an unexpected kind of sign-in")
                stale = challenge.get("stale", "").lower() == "true"
                self._realm = challenge.get("realm", "")
                self._nonce = challenge["nonce"]
                self._nc = 0
                if signed and not stale:
                    # A signed request was turned down for its key, not its nonce.
                    raise OverscanAuthError(_error_message(data) or "Wrong username or API key")
            raise OverscanAuthError("The TV kept turning down the signed request")

    def _authorization(self, method: str, uri: str) -> str:
        assert self._username and self._api_key and self._nonce is not None
        self._nc += 1
        nc = f"{self._nc:08x}"
        cnonce = secrets.token_hex(16)
        realm = self._realm or ""
        response = digest_response(self._username, realm, self._api_key, method, uri, self._nonce, nc, cnonce)
        return (
            f"Digest username={_quote(self._username)}, realm={_quote(realm)}, nonce={_quote(self._nonce)}, "
            f"uri={_quote(uri)}, algorithm=SHA-256, qop=auth, nc={nc}, cnonce={_quote(cnonce)}, "
            f"response={_quote(response)}"
        )

    async def _request(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> tuple[int, Any, Any]:
        url = URL.build(scheme="http", host=self._host, port=self._port, path=path)
        body = None if json_body is None else json.dumps(json_body).encode("utf-8")
        request_headers = dict(headers or {})
        if body is not None:
            request_headers["Content-Type"] = "application/json"
        try:
            async with self._session.request(
                method, url, headers=request_headers, data=body, timeout=REQUEST_TIMEOUT, allow_redirects=False
            ) as response:
                text = await response.text(errors="replace")
                status, response_headers = response.status, response.headers
        except (aiohttp.ClientError, TimeoutError, OSError) as err:
            raise OverscanConnectionError(f"Could not reach the TV at {self._host}:{self._port} ({err})") from err
        try:
            data = json.loads(text) if text else None
        except ValueError as err:
            raise OverscanResponseError("The device did not answer with JSON") from err
        return status, data, response_headers


def _command_error(path: str, status: int, data: Any) -> OverscanError:
    message = _error_message(data)
    if status == 409:
        return OverscanRefusedError(message or "The TV can't do this now")
    return OverscanError(message or f"The TV answered {path} with HTTP {status}")


def _error_message(data: Any) -> str | None:
    if isinstance(data, dict) and isinstance(data.get("error"), str):
        return data["error"]
    return None
