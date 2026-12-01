"""Runs the sync on a schedule and when a calendar changes."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .calendars import HaCalendarSide
from .const import (
    CONF_DAYS_AHEAD,
    CONF_EXCLUDE,
    CONF_INCLUDE,
    CONF_MODE,
    CONF_PICKED,
    CONF_POLL_MINUTES,
    CONF_SOURCE,
    CONF_TAG,
    CONF_TARGET,
    CONF_TWO_WAY,
    DEFAULT_DAYS_AHEAD,
    DEFAULT_POLL_MINUTES,
    DOMAIN,
    REFRESH_COOLDOWN,
    STORAGE_VERSION,
)
from .sync import MODE_ALL, Selection, SideError, SyncEngine, SyncResult, SyncState, keywords

_LOGGER = logging.getLogger(__name__)

type GCalSyncConfigEntry = ConfigEntry[GCalSyncCoordinator]


@dataclass
class SyncStats:
    last_sync: datetime
    linked_events: int
    result: SyncResult


def selection_from_options(options: dict[str, Any]) -> Selection:
    return Selection(
        mode=options.get(CONF_MODE, MODE_ALL),
        picked=frozenset(options.get(CONF_PICKED, [])),
        tag=(options.get(CONF_TAG) or "").strip(),
        include=keywords(options.get(CONF_INCLUDE)),
        exclude=keywords(options.get(CONF_EXCLUDE)),
    )


def sync_window(options: dict[str, Any]) -> tuple[datetime, datetime]:
    start = dt_util.start_of_local_day()
    days = int(options.get(CONF_DAYS_AHEAD) or DEFAULT_DAYS_AHEAD)
    return start, start + timedelta(days=days)


def store_for(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    return Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}")


class GCalSyncCoordinator(DataUpdateCoordinator[SyncStats]):
    """Owns the saved links for one pair of calendars."""

    config_entry: GCalSyncConfigEntry

    def __init__(self, hass: HomeAssistant, entry: GCalSyncConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=entry.title,
            update_interval=timedelta(
                minutes=float(entry.options.get(CONF_POLL_MINUTES) or DEFAULT_POLL_MINUTES)
            ),
            request_refresh_debouncer=Debouncer(
                hass, _LOGGER, cooldown=REFRESH_COOLDOWN, immediate=False
            ),
        )
        self.sides = {
            "a": HaCalendarSide(hass, entry.data[CONF_SOURCE]),
            "b": HaCalendarSide(hass, entry.data[CONF_TARGET]),
        }
        self.state = SyncState()
        self._store = store_for(hass, entry.entry_id)
        self._lock = asyncio.Lock()

    @property
    def two_way(self) -> bool:
        return bool(self.config_entry.options.get(CONF_TWO_WAY))

    @property
    def watched_entities(self) -> list[str]:
        """Calendars whose changes start a sync straight away."""
        entities = [self.sides["a"].entity_id]
        if self.two_way:
            entities.append(self.sides["b"].entity_id)
        return entities

    @callback
    def async_calendar_changed(self, event: Event[EventStateChangedData]) -> None:
        self.hass.async_create_task(self.async_request_refresh())

    async def async_load(self) -> None:
        if data := await self._store.async_load():
            self.state = SyncState.from_dict(data)

    async def async_save(self) -> None:
        await self._store.async_save(self.state.to_dict())

    async def _async_update_data(self) -> SyncStats:
        options = self.config_entry.options
        start, end = sync_window(options)
        async with self._lock:
            engine = SyncEngine(
                self.state,
                self.sides,
                selection_from_options(options),
                two_way=self.two_way,
                start=start,
                end=end,
            )
            try:
                result = await engine.async_run()
            except SideError as err:
                raise UpdateFailed(str(err)) from err
            finally:
                await self.async_save()
        if result.created or result.updated or result.deleted:
            _LOGGER.debug(
                "%s: %d created, %d updated, %d deleted",
                self.name,
                result.created,
                result.updated,
                result.deleted,
            )
        return SyncStats(
            last_sync=dt_util.utcnow(), linked_events=self.state.linked_count, result=result
        )
