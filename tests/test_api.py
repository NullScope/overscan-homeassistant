"""The API client against RFC 7616 and the mock TV."""

from __future__ import annotations

import aiohttp
import pytest

from custom_components.overscan.api import (
    OverscanAuthError,
    OverscanClient,
    OverscanCodeError,
    OverscanConnectionError,
    OverscanError,
    OverscanNameError,
    OverscanRefusedError,
    OverscanResponseError,
    OverscanScreenOffError,
    OverscanSettings,
    OverscanStatus,
    digest_response,
    normalize_code,
    parse_challenge,
    valid_name,
)

from .mock_tv import KITCHEN, LIVING_ROOM, MockTv


def test_digest_matches_rfc7616_example() -> None:
    """RFC 7616 section 3.9.1, SHA-256."""
    assert (
        digest_response(
            "Mufasa",
            "http-auth@example.org",
            "Circle of Life",
            "GET",
            "/dir/index.html",
            "7ypf/xlj9XXwfDPEoM4URrv/xwf94BcCAzFZH4GiTo0v",
            "00000001",
            "f2/wE4q74E6zIJEtWaHKaf5wv/H5QzzpXusqGemxURZJ",
        )
        == "753927fa0e85d155564e2e272a28d1802ca10daf4496794697cf8db5856cb6c1"
    )


def test_parse_challenge_as_the_tv_sends_it() -> None:
    assert parse_challenge('Digest realm="Overscan", qop="auth", algorithm=SHA-256, nonce="a-b_c", stale=true') == {
        "realm": "Overscan",
        "qop": "auth",
        "algorithm": "SHA-256",
        "nonce": "a-b_c",
        "stale": "true",
    }
    assert parse_challenge('Basic realm="x"') is None
    assert parse_challenge(None) is None


def test_code_and_name_rules() -> None:
    assert normalize_code(" k7q-2mx ") == "K7Q2MX"
    assert valid_name("Home Assistant")
    assert not valid_name("")
    assert not valid_name("a" * 65)
    assert not valid_name("Home:Assistant")
    assert not valid_name('Home "HA"')
    assert not valid_name("Casa é")


def test_screen_field() -> None:
    base = {"app": "Overscan", "state": "off"}
    for value in ("on", "dim", "off"):
        assert OverscanStatus.from_json(base | {"screen": value}).screen == value
    # "unknown" from TVs that don't report it.
    assert OverscanStatus.from_json(base | {"screen": "unknown"}).screen is None


async def test_settings_read_and_change(mock_tv: MockTv) -> None:
    async with aiohttp.ClientSession() as session:
        username, key = await OverscanClient(session, "127.0.0.1", mock_tv.server.port).register("K7Q2MX", "HA")
        client = OverscanClient(session, "127.0.0.1", mock_tv.server.port, username, key)
        settings = await client.get_settings()
        assert isinstance(settings, OverscanSettings)
        assert (settings.brightness, settings.area_id, settings.areas_state) == ("standard", LIVING_ROOM, "ready")
        assert [area.name for area in settings.areas] == ["Living room", "Kitchen"]
        assert settings.choices["response_mode"] == ("current", "direct", "output-clocked", "fast")
        assert settings.art_mode is None  # "unknown"

        assert await client.set_setting("brightness", "bright") is True
        assert await client.set_setting("area_id", KITCHEN) is True
        assert (mock_tv.settings["brightness"], mock_tv.settings["area_id"]) == ("bright", KITCHEN)
        # Signed like start and stop: the path, with the GET or POST, is what's signed.
        assert ("POST", f"/v1/settings/area_id/{KITCHEN}", True) in mock_tv.requests

        mock_tv.saves = False
        assert await client.set_setting("colour_mode", "dominant") is False

        with pytest.raises(OverscanError, match="invalid setting"):
            await client.set_setting("brightness", "blinding")
        with pytest.raises(OverscanError, match="Invalid setting"):
            await client.set_setting("brightness", "a b")

        mock_tv.settings["areas_state"] = "loading"
        with pytest.raises(OverscanRefusedError, match="loading rooms"):
            await client.set_setting("area_id", LIVING_ROOM)

        mock_tv.forget_devices()
        with pytest.raises(OverscanAuthError):
            await client.get_settings()


async def test_start_ends_standby(mock_tv: MockTv) -> None:
    mock_tv.status.update(state="standby", enabled=True)
    async with aiohttp.ClientSession() as session:
        username, key = await OverscanClient(session, "127.0.0.1", mock_tv.server.port).register("K7Q2MX", "HA")
        client = OverscanClient(session, "127.0.0.1", mock_tv.server.port, username, key)
        status = await client.get_status()
        assert status.enabled and not status.syncing
        await client.start()
        status = await client.get_status()
        assert (status.state, status.syncing) == ("connecting", True)


async def test_start_refused_while_screen_is_off(mock_tv: MockTv) -> None:
    async with aiohttp.ClientSession() as session:
        username, key = await OverscanClient(session, "127.0.0.1", mock_tv.server.port).register("K7Q2MX", "HA")
        client = OverscanClient(session, "127.0.0.1", mock_tv.server.port, username, key)
        await client.start()
        mock_tv.status["screen"] = "off"
        assert (await client.get_status()).screen == "off"

        # Stopping always works; starting is refused.
        await client.stop()
        assert mock_tv.status["enabled"] is False
        with pytest.raises(OverscanScreenOffError, match="screen is off"):
            await client.start()
        assert mock_tv.status["enabled"] is False

        # Other refusals stay generic.
        mock_tv.status["screen"] = "on"
        mock_tv.refusal = "choose a room in Overscan on the TV first"
        with pytest.raises(OverscanRefusedError) as refused:
            await client.start()
        assert not isinstance(refused.value, OverscanScreenOffError)


async def test_status_register_start_stop(mock_tv: MockTv) -> None:
    async with aiohttp.ClientSession() as session:
        client = OverscanClient(session, "127.0.0.1", mock_tv.server.port)
        status = await client.get_status()
        assert (status.state, status.enabled, status.area, status.version) == ("off", False, "Living room", "1.2.4")

        with pytest.raises(OverscanCodeError):
            await client.register("WRONG1", "Home Assistant")
        username, key = await client.register("k7q2mx", "Home Assistant")
        assert username == "Home Assistant"

        paired = OverscanClient(session, "127.0.0.1", mock_tv.server.port, username, key)
        mock_tv.requests.clear()
        await paired.start()
        assert mock_tv.status["enabled"] is True
        # Challenge first, then the signed request.
        assert mock_tv.requests == [("POST", "/v1/start", False), ("POST", "/v1/start", True)]

        mock_tv.requests.clear()
        await paired.stop()
        assert mock_tv.status["enabled"] is False
        # The nonce is reused with the next counter: one round trip.
        assert mock_tv.requests == [("POST", "/v1/stop", True)]


async def test_stale_nonce_is_renewed(mock_tv: MockTv) -> None:
    async with aiohttp.ClientSession() as session:
        username, key = await OverscanClient(session, "127.0.0.1", mock_tv.server.port).register("K7Q2MX", "HA")
        client = OverscanClient(session, "127.0.0.1", mock_tv.server.port, username, key)
        await client.start()
        mock_tv.nonces.clear()  # As after the TV service restarts.
        mock_tv.requests.clear()
        await client.stop()
        assert mock_tv.status["enabled"] is False
        assert mock_tv.requests == [("POST", "/v1/stop", True), ("POST", "/v1/stop", True)]


async def test_wrong_key_and_forgotten_device(mock_tv: MockTv) -> None:
    async with aiohttp.ClientSession() as session:
        username, key = await OverscanClient(session, "127.0.0.1", mock_tv.server.port).register("K7Q2MX", "HA")
        with pytest.raises(OverscanAuthError):
            await OverscanClient(session, "127.0.0.1", mock_tv.server.port, username, key + "x").start()

        client = OverscanClient(session, "127.0.0.1", mock_tv.server.port, username, key)
        await client.start()
        mock_tv.forget_devices()
        with pytest.raises(OverscanAuthError):
            await client.stop()
        assert mock_tv.status["enabled"] is True

        with pytest.raises(OverscanAuthError):
            await OverscanClient(session, "127.0.0.1", mock_tv.server.port).start()


async def test_refused_and_name_errors(mock_tv: MockTv) -> None:
    async with aiohttp.ClientSession() as session:
        pairing = OverscanClient(session, "127.0.0.1", mock_tv.server.port)
        username, key = await pairing.register("K7Q2MX", "HA")
        with pytest.raises(OverscanNameError) as taken:
            await pairing.register("NEW3PQ", "ha")
        assert taken.value.taken
        with pytest.raises(OverscanNameError) as invalid:
            await pairing.register("NEW3PQ", "a:b")
        assert not invalid.value.taken

        mock_tv.refusal = "choose a room first"
        with pytest.raises(OverscanRefusedError, match="choose a room first"):
            await OverscanClient(session, "127.0.0.1", mock_tv.server.port, username, key).start()


async def test_unreachable_and_wrong_device(mock_tv: MockTv) -> None:
    async with aiohttp.ClientSession() as session:
        port = mock_tv.server.port
        mock_tv.status["app"] = "Something else"
        with pytest.raises(OverscanResponseError):
            await OverscanClient(session, "127.0.0.1", port).get_status()

        await mock_tv.close()
        with pytest.raises(OverscanConnectionError):
            await OverscanClient(session, "127.0.0.1", port).get_status()
