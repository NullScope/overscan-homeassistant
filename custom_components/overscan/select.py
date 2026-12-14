"""Brightness, color, response and room: the TV's sync settings."""

from __future__ import annotations

from dataclasses import replace
import logging

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import (
    AREAS_READY,
    SETTING_AREA,
    SETTING_BRIGHTNESS,
    SETTING_COLOUR_MODE,
    SETTING_RESPONSE_MODE,
    OverscanError,
    OverscanSettings,
)
from .const import DOMAIN
from .coordinator import OverscanConfigEntry
from .entity import OverscanEntity, command_error

_LOGGER = logging.getLogger(__name__)

# The TV answers one request at a time.
PARALLEL_UPDATES = 1

# The choices the TV offered when this was written, for a reply without them.
_DEFAULT_CHOICES = {
    SETTING_BRIGHTNESS: ("dim", "standard", "bright", "brighter", "brightest"),
    SETTING_COLOUR_MODE: ("average", "dominant"),
    SETTING_RESPONSE_MODE: ("current", "direct", "output-clocked", "fast"),
}

DESCRIPTIONS = (
    SelectEntityDescription(
        key=SETTING_BRIGHTNESS, translation_key="brightness", entity_category=EntityCategory.CONFIG
    ),
    SelectEntityDescription(
        key=SETTING_COLOUR_MODE, translation_key="colour_mode", entity_category=EntityCategory.CONFIG
    ),
    SelectEntityDescription(
        key=SETTING_RESPONSE_MODE, translation_key="response_mode", entity_category=EntityCategory.CONFIG
    ),
)
ROOM = SelectEntityDescription(key="room", translation_key="room", entity_category=EntityCategory.CONFIG)


async def async_setup_entry(
    hass: HomeAssistant, entry: OverscanConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add the setting selectors."""
    coordinator = entry.runtime_data
    async_add_entities(
        [
            *(OverscanSettingSelect(coordinator, description) for description in DESCRIPTIONS),
            OverscanRoomSelect(coordinator, ROOM),
        ]
    )


class _OverscanSelect(OverscanEntity, SelectEntity):
    """A setting read from /v1/settings and changed one at a time."""

    @property
    def _settings(self) -> OverscanSettings | None:
        return self.coordinator.data.settings

    async def _set(self, field: str, value: str, updated: OverscanSettings) -> None:
        try:
            saved = await self.coordinator.client.set_setting(field, value)
        except OverscanError as err:
            raise command_error(self.coordinator, err) from err
        if not saved:
            _LOGGER.warning(
                "The TV applied %s %s but couldn't save it; it may change back after a restart", field, value
            )
        # Show the change now; the next poll confirms it.
        self.coordinator.async_set_updated_data(replace(self.coordinator.data, settings=updated))
        await self.coordinator.async_request_refresh()


class OverscanSettingSelect(_OverscanSelect):
    """Brightness, color or response, with the choices the TV offers."""

    @property
    def available(self) -> bool:
        return super().available and self._settings is not None and self.current_option is not None

    @property
    def options(self) -> list[str]:
        settings = self._settings
        key = self.entity_description.key
        return list((settings.choices.get(key) if settings else None) or _DEFAULT_CHOICES[key])

    @property
    def current_option(self) -> str | None:
        settings = self._settings
        return getattr(settings, self.entity_description.key) if settings else None

    async def async_select_option(self, option: str) -> None:
        key = self.entity_description.key
        await self._set(key, option, replace(self._settings, **{key: option}))


class OverscanRoomSelect(_OverscanSelect):
    """The Entertainment area. Changing it during sync releases the old room first."""

    @property
    def _labels(self) -> dict[str, str]:
        """Area ID to option. A repeated name gets a number, so every option is distinct."""
        settings = self._settings
        labels: dict[str, str] = {}
        if settings is None:
            return labels
        seen: dict[str, int] = {}
        for area in settings.areas:
            seen[area.name] = seen.get(area.name, 0) + 1
            labels[area.id] = area.name if seen[area.name] == 1 else f"{area.name} ({seen[area.name]})"
        return labels

    @property
    def available(self) -> bool:
        settings = self._settings
        # While the TV reads or can't read the room list, there is nothing to choose from.
        return (
            super().available and settings is not None and settings.areas_state == AREAS_READY and bool(settings.areas)
        )

    @property
    def options(self) -> list[str]:
        return list(self._labels.values())

    @property
    def current_option(self) -> str | None:
        settings = self._settings
        return self._labels.get(settings.area_id) if settings and settings.area_id else None

    async def async_select_option(self, option: str) -> None:
        area_id = next((area_id for area_id, label in self._labels.items() if label == option), None)
        if area_id is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="unknown_room", translation_placeholders={"room": option}
            )
        await self._set(SETTING_AREA, area_id, replace(self._settings, area_id=area_id))
