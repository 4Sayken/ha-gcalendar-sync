"""Last-sync sensor."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import GCalSyncConfigEntry
from .entity import GCalSyncEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GCalSyncConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([LastSyncSensor(entry.runtime_data, "last_sync")])


class LastSyncSensor(GCalSyncEntity, SensorEntity):
    """When the pair last synced, with counts as attributes."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def native_value(self) -> datetime | None:
        data = self.coordinator.data
        return data.last_sync if data else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        push = self.coordinator.push
        attrs: dict[str, Any] = {
            "linked_events": self.coordinator.state.active_count,
            "push_notifications": "on" if push is not None and push.active else "off",
        }
        if data := self.coordinator.data:
            attrs.update(
                created=data.result.created,
                updated=data.result.updated,
                deleted=data.result.deleted,
                errors=data.result.errors,
            )
        return attrs
