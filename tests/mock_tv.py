"""A stand-in for the Overscan TV service's local API, following tv/service/LocalApi.cs,
tv/service/ApiSettings.cs and tv/core/ApiAccess.cs in the Overscan repository."""

from __future__ import annotations

import hashlib
import re
import secrets
from typing import Any

from aiohttp import web
from aiohttp.test_utils import TestServer

REALM = "Overscan"
LIVING_ROOM = "00000000-0000-0000-0000-000000000001"
KITCHEN = "00000000-0000-0000-0000-000000000002"
CHOICES = {
    "brightness": ["dim", "standard", "bright", "brighter", "brightest"],
    "colour_mode": ["average", "dominant"],
    "response_mode": ["current", "direct", "output-clocked", "fast"],
}


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _parse(header: str | None) -> dict[str, str] | None:
    if not header or not header.lower().startswith("digest "):
        return None
    values: dict[str, str] = {}
    for m in re.finditer(r'(\w+)=(?:"((?:[^"\\]|\\.)*)"|([^\s,]+))', header[7:]):
        values[m.group(1).lower()] = re.sub(r"\\(.)", r"\1", m.group(2)) if m.group(2) is not None else m.group(3)
    return values


class MockTv:
    """Holds the TV's state; tests change it directly."""

    def __init__(self) -> None:
        self.status: dict[str, Any] = {
            "app": "Overscan",
            "version": "1.2.4",
            "state": "off",
            "enabled": False,
            "receiving": False,
            "area": "Living room",
            "screen": "on",
            "service_uptime_seconds": 120,
        }
        self.settings: dict[str, Any] = {
            "brightness": "standard",
            "colour_mode": "average",
            "response_mode": "output-clocked",
            "area_id": LIVING_ROOM,
            "areas": [{"id": LIVING_ROOM, "name": "Living room"}, {"id": KITCHEN, "name": "Kitchen"}],
            "areas_state": "ready",
            "choices": CHOICES,
            "resume_on_wake": False,
            "screen": "on",
            "art_mode_policy": "sync",
            "art_mode": "unknown",
            "art_seen": False,
            "art_paused": False,
        }
        # Setup not finished on the TV: settings answer 409.
        self.setup_done = True
        self.art_reports: list[str] = []
        self.saves = True
        self.code: str | None = "K7Q2MX"
        self.clients: dict[str, str] = {}  # name -> HA1
        self.nonces: dict[str, int] = {}  # nonce -> last nc
        self.refusal: str | None = None
        self.requests: list[tuple[str, str, bool]] = []  # method, path, had Authorization
        self.server: TestServer | None = None

    def app(self) -> web.Application:
        app = web.Application()
        app.router.add_get("/v1/status", self._status)
        app.router.add_post("/v1/register", self._register)
        app.router.add_post("/v1/start", self._start)
        app.router.add_post("/v1/stop", self._stop)
        app.router.add_get("/v1/settings", self._read_settings)
        app.router.add_post("/v1/settings/{field}/{value}", self._change_setting)
        app.router.add_post("/v1/art-mode/{state}", self._art_mode)
        return app

    async def start(self, port: int | None = None) -> int:
        self.server = TestServer(self.app(), host="127.0.0.1", port=port)
        await self.server.start_server()
        return self.server.port

    async def close(self) -> None:
        if self.server:
            await self.server.close()

    def forget_devices(self) -> None:
        self.clients.clear()

    def _record(self, request: web.Request) -> None:
        self.requests.append((request.method, request.path, "Authorization" in request.headers))

    async def _status(self, request: web.Request) -> web.Response:
        self._record(request)
        return web.json_response(self.status)

    async def _register(self, request: web.Request) -> web.Response:
        self._record(request)
        try:
            body = await request.json()
            code, name = body["code"], body["name"]
        except Exception:  # noqa: BLE001
            return web.json_response({"error": 'send JSON with "code" and "name"'}, status=400)
        if self.code is None or not isinstance(code, str) or code.upper() != self.code:
            return web.json_response({"error": "wrong or expired code"}, status=403)
        if not isinstance(name, str) or not 0 < len(name) <= 64 or any(c in '"\\:' or not " " <= c <= "~" for c in name):
            return web.json_response({"error": "name must be 1 to 64 printable ASCII characters"}, status=400)
        if any(existing.casefold() == name.casefold() for existing in self.clients):
            return web.json_response({"error": "a device with this name is already registered; choose another name"}, status=400)
        key = secrets.token_urlsafe(32)
        self.clients[name] = _sha(f"{name}:{REALM}:{key}")
        self.code = "NEW3PQ"
        return web.json_response({"username": name, "api_key": key})

    async def _start(self, request: web.Request) -> web.Response:
        return self._set(request, True)

    async def _stop(self, request: web.Request) -> web.Response:
        return self._set(request, False)

    def _challenge(self, stale: bool) -> str:
        nonce = secrets.token_urlsafe(18)
        self.nonces[nonce] = 0
        return f'Digest realm="{REALM}", qop="auth", algorithm=SHA-256, nonce="{nonce}"' + (", stale=true" if stale else "")

    def _unauthorized(self, request: web.Request) -> web.Response | None:
        """The 401 reply for an unsigned or wrongly signed request, or None when it's signed."""
        header = request.headers.get("Authorization")
        client, stale = self._authorize(request.method, request.raw_path, header)
        if client is not None:
            return None
        return web.json_response(
            {"error": "authentication required" if header is None else "nonce expired or already used; retry" if stale else "wrong username or API key"},
            status=401,
            headers={"WWW-Authenticate": self._challenge(stale)},
        )

    async def _read_settings(self, request: web.Request) -> web.Response:
        self._record(request)
        if (denied := self._unauthorized(request)) is not None:
            return denied
        if not self.setup_done:
            return web.json_response({"error": "open Overscan on the TV to finish setup"}, status=409)
        return web.json_response(self.settings | {"screen": self.status["screen"]})

    async def _change_setting(self, request: web.Request) -> web.Response:
        self._record(request)
        if (denied := self._unauthorized(request)) is not None:
            return denied
        if not self.setup_done:
            return web.json_response({"error": "open Overscan on the TV to finish setup"}, status=409)
        field, value = request.match_info["field"], request.match_info["value"]
        if field in CHOICES and value in CHOICES[field]:
            self.settings[field] = value
            return web.json_response({field: value, "saved": self.saves})
        if field == "area_id" and any(area["id"] == value for area in self.settings["areas"]):
            if self.settings["areas_state"] != "ready":
                return web.json_response({"error": "loading rooms. Retry after GET /v1/settings shows ready"}, status=409)
            self.settings["area_id"] = value
            self.status["area"] = next(area["name"] for area in self.settings["areas"] if area["id"] == value)
            return web.json_response({field: value, "saved": True})
        return web.json_response({"error": "invalid setting or value. See GET /v1/settings"}, status=400)

    async def _art_mode(self, request: web.Request) -> web.Response:
        """NativeSyncService.ObserveArtMode: only with Pause via API and the screen on."""
        self._record(request)
        if (denied := self._unauthorized(request)) is not None:
            return denied
        state = request.match_info["state"]
        if state not in ("on", "off", "unknown"):
            return web.json_response({"error": "invalid setting or value. See GET /v1/settings"}, status=400)
        if self.settings["art_mode_policy"] != "external" or self.status["screen"] == "off":
            return web.json_response({"error": "the TV must be awake with Pause via API selected in Art Mode"}, status=409)
        self.art_reports.append(state)
        if state != "unknown":
            self.settings["art_mode"] = state
            self.settings["art_paused"] = state == "on"
            self.settings["art_seen"] = self.settings["art_seen"] or state == "on"
        return web.json_response({"art_mode": state, "art_paused": self.settings["art_paused"]})

    def screen_off_and_on(self) -> None:
        """A screen-off cycle: with Pause via API the TV holds sync and forgets the reading."""
        if self.settings["art_mode_policy"] == "external":
            self.settings.update(art_mode="unknown", art_paused=True)

    def _set(self, request: web.Request, enabled: bool) -> web.Response:
        self._record(request)
        if (denied := self._unauthorized(request)) is not None:
            return denied
        if self.refusal:
            return web.json_response({"error": self.refusal}, status=409)
        # ServiceApp.SetSyncFromApi: /start needs the screen on; /stop always works.
        if enabled and self.status.get("screen") == "off":
            return web.json_response({"error": "the TV screen is off"}, status=409)
        # A start ends a standby, as opening the menu does.
        self.status["enabled"] = enabled
        self.status["state"] = "connecting" if enabled else "off"
        return web.json_response({"enabled": enabled})

    def _authorize(self, method: str, uri: str, header: str | None) -> tuple[str | None, bool]:
        p = _parse(header)
        required = ("username", "realm", "nonce", "uri", "response", "qop", "nc", "cnonce", "algorithm")
        if p is None or any(name not in p for name in required):
            return None, False
        if (
            p["realm"] != REALM
            or p["qop"] != "auth"
            or p["uri"] != uri
            or not p["cnonce"]
            or p["algorithm"].upper() != "SHA-256"
            or not re.fullmatch(r"[0-9a-fA-F]{8}", p["nc"])
        ):
            return None, False
        ha1 = self.clients.get(p["username"])
        if ha1 is None:
            return None, False
        expected = _sha(f"{ha1}:{p['nonce']}:{p['nc']}:{p['cnonce']}:auth:{_sha(f'{method}:{uri}')}")
        if expected != p["response"].lower():
            return None, False
        count = int(p["nc"], 16)
        if p["nonce"] not in self.nonces or count <= self.nonces[p["nonce"]]:
            return None, True
        self.nonces[p["nonce"]] = count
        return p["username"], False
