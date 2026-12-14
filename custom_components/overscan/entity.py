"""Base entity for Overscan."""

from __future__ import annotations

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import OverscanAuthError, OverscanConnectionError, OverscanError, OverscanRefusedError
from .const import DOMAIN
from .coordinator import OverscanCoordinator


class OverscanEntity(CoordinatorEntity[OverscanCoordinator]):
    """An entity of the Overscan device for one TV."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: OverscanCoordinator, description: EntityDescription) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name="Overscan",
            manufacturer="Overscan",
            model="Hue sync for Samsung Tizen TVs",
            sw_version=coordinator.data.status.version if coordinator.data else None,
        )


def command_error(coordinator: OverscanCoordinator, err: OverscanError) -> HomeAssistantError:
    """The error to show for a command the TV turned down or never got."""
    if isinstance(err, OverscanAuthError):
        # The TV forgot this device, so pairing again is the only fix.
        coordinator.config_entry.async_start_reauth(coordinator.hass)
        return HomeAssistantError(translation_domain=DOMAIN, translation_key="auth_failed")
    if isinstance(err, OverscanRefusedError):
        return HomeAssistantError(
            translation_domain=DOMAIN, translation_key="refused", translation_placeholders={"reason": str(err)}
        )
    if isinstance(err, OverscanConnectionError):
        return HomeAssistantError(
            translation_domain=DOMAIN, translation_key="cannot_connect", translation_placeholders={"error": str(err)}
        )
    return HomeAssistantError(
        translation_domain=DOMAIN, translation_key="command_failed", translation_placeholders={"error": str(err)}
    )
