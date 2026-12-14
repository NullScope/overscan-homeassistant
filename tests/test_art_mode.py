"""Art Mode reports from a chosen binary sensor, for Pause via API."""

from __future__ import annotations

import aiohttp
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.overscan.api import OverscanClient
from custom_components.overscan.const import CONF_API_KEY, CONF_ART_MODE_ENTITY, DOMAIN
from homeassistant.const import CONF_HOST, CONF_PORT, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from .mock_tv import MockTv

SENSOR = "binary_sensor.frame_art_mode"


async def _setup(hass: HomeAssistant, tv: MockTv, options: dict | None = None) -> MockConfigEntry:
    async with aiohttp.ClientSession() as session:
        username, key = await OverscanClient(session, "127.0.0.1", tv.server.port).register("K7Q2MX", "Home Assistant")
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_HOST: "127.0.0.1", CONF_PORT: tv.server.port, CONF_USERNAME: username, CONF_API_KEY: key},
        options=options or {},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    return entry


async def _poll(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_reports_the_sensor_with_pause_via_api(hass: HomeAssistant, mock_tv: MockTv) -> None:
    # Pause via API at startup: the TV holds sync until it hears artwork ended.
    mock_tv.settings.update(art_mode_policy="external", art_paused=True)
    hass.states.async_set(SENSOR, "off")
    entry = await _setup(hass, mock_tv, {CONF_ART_MODE_ENTITY: SENSOR})
    assert mock_tv.art_reports == ["off"]
    assert mock_tv.settings["art_paused"] is False
    assert hass.states.get("binary_sensor.overscan_art_mode_pause").state == "off"

    # Artwork on and off again: each change is sent once.
    hass.states.async_set(SENSOR, "on")
    await hass.async_block_till_done(wait_background_tasks=True)
    await _poll(hass, entry)
    assert mock_tv.art_reports == ["off", "on"]
    assert hass.states.get("sensor.overscan_art_mode").state == "on"

    # A screen-off cycle clears the TV's reading; the next poll reports it again.
    mock_tv.screen_off_and_on()
    await _poll(hass, entry)
    assert mock_tv.art_reports == ["off", "on", "on"]

    # No reading, no report.
    hass.states.async_set(SENSOR, "unavailable")
    await hass.async_block_till_done(wait_background_tasks=True)
    await _poll(hass, entry)
    assert mock_tv.art_reports == ["off", "on", "on"]
    # Reporting never changes the Sync switch.
    assert mock_tv.status["enabled"] is False


async def test_no_reports_without_pause_via_api_or_while_screen_off(hass: HomeAssistant, mock_tv: MockTv) -> None:
    hass.states.async_set(SENSOR, "on")
    entry = await _setup(hass, mock_tv, {CONF_ART_MODE_ENTITY: SENSOR})
    assert mock_tv.art_reports == []

    mock_tv.settings["art_mode_policy"] = "external"
    mock_tv.status["screen"] = "off"
    await _poll(hass, entry)
    assert mock_tv.art_reports == []

    mock_tv.status["screen"] = "on"
    await _poll(hass, entry)
    assert mock_tv.art_reports == ["on"]


async def test_options_choose_and_clear_the_sensor(hass: HomeAssistant, mock_tv: MockTv) -> None:
    mock_tv.settings["art_mode_policy"] = "external"
    hass.states.async_set(SENSOR, "off")
    entry = await _setup(hass, mock_tv)
    assert mock_tv.art_reports == []

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(result["flow_id"], {CONF_ART_MODE_ENTITY: SENSOR})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.options == {CONF_ART_MODE_ENTITY: SENSOR}
    assert mock_tv.art_reports == ["off"]

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.options == {}
    hass.states.async_set(SENSOR, "on")
    await hass.async_block_till_done(wait_background_tasks=True)
    await _poll(hass, entry)
    assert mock_tv.art_reports == ["off"]
