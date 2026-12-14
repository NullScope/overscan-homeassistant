"""The Overscan integration: sync state and control of Overscan on a Samsung Tizen TV."""

from __future__ import annotations

from homeassistant.const import CONF_HOST, CONF_PORT, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import DEFAULT_PORT, OverscanClient
from .art_mode import ArtModeReporter
from .const import CONF_API_KEY, CONF_ART_MODE_ENTITY, DOMAIN
from .coordinator import OverscanConfigEntry, OverscanCoordinator

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.SELECT, Platform.SENSOR, Platform.SWITCH]


async def async_setup_entry(hass: HomeAssistant, entry: OverscanConfigEntry) -> bool:
    """Connect to the TV; retried later while it can't be reached."""
    client = OverscanClient(
        async_get_clientsession(hass),
        entry.data[CONF_HOST],
        entry.data.get(CONF_PORT, DEFAULT_PORT),
        entry.data[CONF_USERNAME],
        entry.data[CONF_API_KEY],
    )
    # The Room selector replaced the Entertainment area sensor in 1.3.0.
    registry = er.async_get(hass)
    if old_area := registry.async_get_entity_id(Platform.SENSOR, DOMAIN, f"{entry.entry_id}_area"):
        registry.async_remove(old_area)

    coordinator = OverscanCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Art Mode reports for Pause via API, from the sensor chosen in the options.
    reporter = ArtModeReporter(hass, coordinator)
    reporter.async_set_entity(entry.options.get(CONF_ART_MODE_ENTITY))
    entry.async_on_unload(reporter.async_stop)

    async def _options_updated(hass: HomeAssistant, entry: OverscanConfigEntry) -> None:
        reporter.async_set_entity(entry.options.get(CONF_ART_MODE_ENTITY))

    entry.async_on_unload(entry.add_update_listener(_options_updated))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: OverscanConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
