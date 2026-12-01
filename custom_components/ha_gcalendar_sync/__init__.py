"""HA Gcalendar Sync: copy chosen events from one Home Assistant calendar to another."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.start import async_at_started

from .const import DOMAIN
from .coordinator import GCalSyncConfigEntry, GCalSyncCoordinator, store_for

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.BUTTON, Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: GCalSyncConfigEntry) -> bool:
    """Set up one sync pair."""
    coordinator = GCalSyncCoordinator(hass, entry)
    await coordinator.async_load()
    entry.runtime_data = coordinator

    entry.async_on_unload(
        async_track_state_change_event(
            hass, coordinator.watched_entities, coordinator.async_calendar_changed
        )
    )
    entry.async_on_unload(entry.add_update_listener(_async_entry_updated))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Calendars from other integrations may still be loading during startup, so
    # the first sync waits until Home Assistant has started.
    async def _first_sync(_hass: HomeAssistant) -> None:
        entry.async_create_background_task(
            hass, coordinator.async_refresh(), f"{DOMAIN} sync {entry.title}"
        )

    entry.async_on_unload(async_at_started(hass, _first_sync))
    return True


async def _async_entry_updated(hass: HomeAssistant, entry: GCalSyncConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: GCalSyncConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    await entry.runtime_data.async_save()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Forget the saved links. Events already copied stay where they are."""
    await store_for(hass, entry.entry_id).async_remove()


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if entry.version == 1:
        _LOGGER.error(
            "%s was set up with version 0.1.0, which signed in to Google directly. "
            "Version 0.2.0 syncs Home Assistant calendars instead: delete this entry "
            "and add it again",
            entry.title,
        )
        return False
    return True
