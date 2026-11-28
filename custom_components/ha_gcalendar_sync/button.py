"""Sync-now button."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import GCalSyncConfigEntry
from .entity import GCalSyncEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GCalSyncConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([SyncNowButton(entry.runtime_data, "sync_now")])


class SyncNowButton(GCalSyncEntity, ButtonEntity):
    """Sync the pair straight away."""

    async def async_press(self) -> None:
        await self.coordinator.async_refresh()
