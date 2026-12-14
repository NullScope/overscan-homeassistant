"""Reports a Home Assistant sensor's Art Mode reading to the TV, for Pause via API.

With Pause via API, the TV holds sync at startup and after each time its
screen was off, until a paired device reports that artwork has ended. The
reporter sends the chosen binary sensor's state when it changes, and whenever
a poll shows the TV's last reading differs from it, which covers both of those
waits. It never starts or stops sync: the TV keeps its Sync switch as it is.
"""

from __future__ import annotations

from collections.abc import Callable
import logging

from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers.event import async_track_state_change_event

from .api import ART_MODE_EXTERNAL, SCREEN_OFF, OverscanError, OverscanRefusedError
from .coordinator import OverscanCoordinator

_LOGGER = logging.getLogger(__name__)


class ArtModeReporter:
    """Keeps the TV's Art Mode reading in step with one binary sensor."""

    def __init__(self, hass: HomeAssistant, coordinator: OverscanCoordinator) -> None:
        self._hass = hass
        self._coordinator = coordinator
        self._entity_id: str | None = None
        self._unsub_state: Callable[[], None] | None = None
        self._unsub_coordinator: Callable[[], None] | None = None
        self._sending = False

    @callback
    def async_set_entity(self, entity_id: str | None) -> None:
        """Follow ``entity_id``, or stop reporting when it is None."""
        if entity_id == self._entity_id:
            return
        self.async_stop()
        self._entity_id = entity_id
        if entity_id is None:
            return
        self._unsub_state = async_track_state_change_event(self._hass, entity_id, self._handle_state_change)
        self._unsub_coordinator = self._coordinator.async_add_listener(self._async_check)
        self._async_check()

    @callback
    def async_stop(self) -> None:
        """Stop listening."""
        for unsub in (self._unsub_state, self._unsub_coordinator):
            if unsub is not None:
                unsub()
        self._unsub_state = self._unsub_coordinator = None
        self._entity_id = None

    @callback
    def _handle_state_change(self, event: Event[EventStateChangedData]) -> None:
        self._async_check()

    def _reading(self) -> str | None:
        """on or off from the sensor. Unavailable or unknown is no reading, so nothing is sent."""
        state = self._hass.states.get(self._entity_id) if self._entity_id else None
        if state is None or state.state not in (STATE_ON, STATE_OFF):
            return None
        return state.state

    @callback
    def _async_check(self) -> None:
        data = self._coordinator.data
        reading = self._reading()
        if self._sending or reading is None or data is None or data.settings is None:
            return
        # Wait for the TV to answer again rather than report into a failing poll.
        if not self._coordinator.last_update_success:
            return
        # The TV accepts reports only with Pause via API chosen and the screen on.
        if data.settings.art_mode_policy != ART_MODE_EXTERNAL or data.status.screen == SCREEN_OFF:
            return
        # After a wake the TV's reading is unknown again, so this sends it anew.
        if data.settings.art_mode == reading:
            return
        self._sending = True
        self._coordinator.config_entry.async_create_background_task(
            self._hass, self._async_report(reading), "overscan art mode report"
        )

    async def _async_report(self, reading: str) -> None:
        try:
            await self._coordinator.client.report_art_mode(reading)
        except OverscanRefusedError as err:
            # The screen turned off, or the TV's Art Mode setting changed, since the last poll.
            _LOGGER.debug("The TV didn't take the Art Mode report: %s", err)
            return
        except OverscanError as err:
            _LOGGER.warning("Couldn't report Art Mode %s to the TV: %s", reading, err)
            return
        finally:
            self._sending = False
        _LOGGER.debug("Reported Art Mode %s from %s", reading, self._entity_id)
        await self._coordinator.async_request_refresh()
