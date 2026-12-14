"""State, Screen, Art Mode and when the TV service started."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .api import ART_MODE_POLICIES, SCREEN_STATES
from .const import SYNC_STATES
from .coordinator import OverscanConfigEntry, OverscanCoordinator, OverscanData
from .entity import OverscanEntity

PARALLEL_UPDATES = 0

# Uptime is whole seconds read at poll time; ignore drift smaller than this so
# the start time doesn't change on every poll.
_START_TOLERANCE = timedelta(seconds=30)


@dataclass(frozen=True, kw_only=True)
class OverscanSensorDescription(SensorEntityDescription):
    """A sensor read from /v1/status, or from /v1/settings."""

    value_fn: Callable[[OverscanData], str | None]
    needs_settings: bool = False


STATE = OverscanSensorDescription(
    key="state",
    translation_key="state",
    device_class=SensorDeviceClass.ENUM,
    options=SYNC_STATES,
    # A state added by a newer Overscan shows as unknown rather than failing.
    value_fn=lambda data: data.status.state if data.status.state in SYNC_STATES else None,
)
SCREEN = OverscanSensorDescription(
    key="screen",
    translation_key="screen",
    device_class=SensorDeviceClass.ENUM,
    options=list(SCREEN_STATES),
    # Unknown where the TV doesn't report it.
    value_fn=lambda data: data.status.screen,
)
ART_MODE_POLICY = OverscanSensorDescription(
    key="art_mode_policy",
    translation_key="art_mode_policy",
    device_class=SensorDeviceClass.ENUM,
    options=list(ART_MODE_POLICIES),
    entity_category=EntityCategory.DIAGNOSTIC,
    needs_settings=True,
    value_fn=lambda data: (
        data.settings.art_mode_policy if data.settings and data.settings.art_mode_policy in ART_MODE_POLICIES else None
    ),
)
ART_MODE = OverscanSensorDescription(
    key="art_mode",
    translation_key="art_mode",
    device_class=SensorDeviceClass.ENUM,
    options=["on", "off"],
    entity_category=EntityCategory.DIAGNOSTIC,
    needs_settings=True,
    # Unknown until the TV, or the device Pause via API listens to, has a reading.
    value_fn=lambda data: data.settings.art_mode if data.settings else None,
)
SERVICE_STARTED = SensorEntityDescription(
    key="service_started",
    translation_key="service_started",
    device_class=SensorDeviceClass.TIMESTAMP,
    entity_category=EntityCategory.DIAGNOSTIC,
)


async def async_setup_entry(
    hass: HomeAssistant, entry: OverscanConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add the sensors."""
    coordinator = entry.runtime_data
    async_add_entities(
        [
            OverscanSensor(coordinator, STATE),
            OverscanSensor(coordinator, SCREEN),
            OverscanSensor(coordinator, ART_MODE_POLICY),
            OverscanSensor(coordinator, ART_MODE),
            OverscanServiceStartedSensor(coordinator, SERVICE_STARTED),
        ]
    )


class OverscanSensor(OverscanEntity, SensorEntity):
    """A value from /v1/status or /v1/settings."""

    entity_description: OverscanSensorDescription

    @property
    def available(self) -> bool:
        return super().available and (
            not self.entity_description.needs_settings or self.coordinator.data.settings is not None
        )

    @property
    def native_value(self) -> str | None:
        return self.entity_description.value_fn(self.coordinator.data)


class OverscanServiceStartedSensor(OverscanEntity, SensorEntity):
    """When the TV service last started, from its uptime."""

    def __init__(self, coordinator: OverscanCoordinator, description: SensorEntityDescription) -> None:
        super().__init__(coordinator, description)
        self._started: datetime | None = None
        self._update_started()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._update_started()
        super()._handle_coordinator_update()

    def _update_started(self) -> None:
        uptime = self.coordinator.data.status.service_uptime_seconds if self.coordinator.data else None
        if uptime is None:
            self._started = None
            return
        started = (dt_util.utcnow() - timedelta(seconds=uptime)).replace(microsecond=0)
        if self._started is None or abs(started - self._started) > _START_TOLERANCE:
            self._started = started

    @property
    def native_value(self) -> datetime | None:
        return self._started
