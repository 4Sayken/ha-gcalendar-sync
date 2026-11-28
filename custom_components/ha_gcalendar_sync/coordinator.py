"""Runs the sync on a schedule and when Google pushes a change."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import GoogleAuthError, GoogleCalendarError
from .const import (
    CONF_CALENDAR_A,
    CONF_CALENDAR_B,
    CONF_POLL_MINUTES,
    DOMAIN,
    POLL_MINUTES_WITH_PUSH,
    POLL_MINUTES_WITHOUT_PUSH,
    REFRESH_COOLDOWN,
    STORAGE_VERSION,
)
from .sync import CalendarApi, Filters, SyncEngine, SyncResult, SyncState

if TYPE_CHECKING:
    from .push import PushManager

_LOGGER = logging.getLogger(__name__)

type GCalSyncConfigEntry = ConfigEntry[GCalSyncCoordinator]


@dataclass
class SyncStats:
    last_sync: datetime
    linked_events: int
    result: SyncResult


def store_for(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    return Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}")


class GCalSyncCoordinator(DataUpdateCoordinator[SyncStats]):
    """Owns the saved sync state for one pair of calendars."""

    config_entry: GCalSyncConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: GCalSyncConfigEntry, apis: dict[str, CalendarApi]
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=entry.title,
            update_interval=timedelta(minutes=POLL_MINUTES_WITHOUT_PUSH),
            request_refresh_debouncer=Debouncer(
                hass, _LOGGER, cooldown=REFRESH_COOLDOWN, immediate=False
            ),
        )
        self.apis = apis
        self.calendars = {"a": entry.data[CONF_CALENDAR_A], "b": entry.data[CONF_CALENDAR_B]}
        self.state = SyncState()
        self.push: PushManager | None = None
        self.options_snapshot = dict(entry.options)
        self._store = store_for(hass, entry.entry_id)
        self._lock = asyncio.Lock()

    async def async_load(self) -> None:
        if data := await self._store.async_load():
            self.state = SyncState.from_dict(data)

    async def async_save(self) -> None:
        await self._store.async_save(self.state.to_dict())

    def set_poll_interval(self, push_active: bool) -> None:
        minutes = self.config_entry.options.get(CONF_POLL_MINUTES) or (
            POLL_MINUTES_WITH_PUSH if push_active else POLL_MINUTES_WITHOUT_PUSH
        )
        self.update_interval = timedelta(minutes=float(minutes))

    async def _async_update_data(self) -> SyncStats:
        async with self._lock:
            engine = SyncEngine(
                self.state,
                self.apis,
                self.calendars,
                self.config_entry.unique_id or self.config_entry.entry_id,
                Filters.from_options(self.config_entry.options),
            )
            try:
                result = await engine.async_run()
            except GoogleAuthError as err:
                raise ConfigEntryAuthFailed("Google sign-in has expired") from err
            except GoogleCalendarError as err:
                raise UpdateFailed(f"Couldn't sync with Google Calendar: {err}") from err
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
        if self.push is not None:
            await self.push.async_renew()
        return SyncStats(
            last_sync=dt_util.utcnow(), linked_events=self.state.active_count, result=result
        )
