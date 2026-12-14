"""Polls the TV's /v1/status and /v1/settings."""

from __future__ import annotations

from dataclasses import dataclass
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    OverscanAuthError,
    OverscanClient,
    OverscanConnectionError,
    OverscanError,
    OverscanSettings,
    OverscanStatus,
)
from .const import DOMAIN, SCAN_INTERVAL

_LOGGER = logging.getLogger(__name__)

type OverscanConfigEntry = ConfigEntry[OverscanCoordinator]


@dataclass(frozen=True, slots=True)
class OverscanData:
    """What one poll read from the TV."""

    status: OverscanStatus
    # None while the TV can't answer it, for example before setup is finished.
    settings: OverscanSettings | None


class OverscanCoordinator(DataUpdateCoordinator[OverscanData]):
    """Reads the sync state and the settings of one TV."""

    config_entry: OverscanConfigEntry

    def __init__(self, hass: HomeAssistant, entry: OverscanConfigEntry, client: OverscanClient) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=DOMAIN, update_interval=SCAN_INTERVAL)
        self.client = client

    async def _async_update_data(self) -> OverscanData:
        try:
            status = await self.client.get_status()
            settings = await self._get_settings()
        except OverscanAuthError as err:
            # The TV forgot this device: pairing again is the only fix.
            raise ConfigEntryAuthFailed(translation_domain=DOMAIN, translation_key="auth_failed") from err
        except OverscanError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        return OverscanData(status, settings)

    async def _get_settings(self) -> OverscanSettings | None:
        try:
            return await self.client.get_settings()
        except (OverscanAuthError, OverscanConnectionError):
            raise
        except OverscanError as err:
            # Status still works; only the settings entities wait.
            _LOGGER.debug("Couldn't read the settings: %s", err)
            return None
