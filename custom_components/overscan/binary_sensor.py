"""Whether picture colors are arriving, and the TV's wake and Art Mode state."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.binary_sensor import BinarySensorEntity, BinarySensorEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import OverscanConfigEntry, OverscanData
from .entity import OverscanEntity

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class OverscanBinarySensorDescription(BinarySensorEntityDescription):
    """A binary sensor read from /v1/status, or from /v1/settings."""

    value_fn: Callable[[OverscanData], bool | None]
    needs_settings: bool = False


DESCRIPTIONS = (
    # On while recent picture colors are arriving from the TV's capture.
    OverscanBinarySensorDescription(
        key="receiving",
        translation_key="receiving",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: data.status.receiving,
    ),
    # Whether sync left on resumes by itself after the TV wakes.
    OverscanBinarySensorDescription(
        key="resume_on_wake",
        translation_key="resume_on_wake",
        entity_category=EntityCategory.DIAGNOSTIC,
        needs_settings=True,
        value_fn=lambda data: data.settings.resume_on_wake if data.settings else None,
    ),
    # On while Art Mode, or a missing Art Mode report, holds sync.
    OverscanBinarySensorDescription(
        key="art_paused",
        translation_key="art_paused",
        entity_category=EntityCategory.DIAGNOSTIC,
        needs_settings=True,
        value_fn=lambda data: data.settings.art_paused if data.settings else None,
    ),
    # Whether the TV saw artwork since its service started.
    OverscanBinarySensorDescription(
        key="art_seen",
        translation_key="art_seen",
        entity_category=EntityCategory.DIAGNOSTIC,
        needs_settings=True,
        value_fn=lambda data: data.settings.art_seen if data.settings else None,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: OverscanConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add the binary sensors."""
    async_add_entities(OverscanBinarySensor(entry.runtime_data, description) for description in DESCRIPTIONS)


class OverscanBinarySensor(OverscanEntity, BinarySensorEntity):
    """A flag from /v1/status or /v1/settings."""

    entity_description: OverscanBinarySensorDescription

    @property
    def available(self) -> bool:
        return super().available and (
            not self.entity_description.needs_settings or self.coordinator.data.settings is not None
        )

    @property
    def is_on(self) -> bool | None:
        return self.entity_description.value_fn(self.coordinator.data)
