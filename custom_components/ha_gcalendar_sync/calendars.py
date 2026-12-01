"""Read and write Home Assistant calendar entities for the sync engine."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from homeassistant.components.calendar import (
    DOMAIN as CALENDAR_DOMAIN,
    CalendarEntity,
    CalendarEntityFeature,
)
from homeassistant.const import ATTR_FRIENDLY_NAME, ATTR_SUPPORTED_FEATURES
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .sync import Content, Ev, SideError


def calendar_name(hass: HomeAssistant, entity_id: str) -> str:
    state = hass.states.get(entity_id)
    if state is not None and (name := state.attributes.get(ATTR_FRIENDLY_NAME)):
        return str(name)
    return entity_id


def calendar_features(hass: HomeAssistant, entity_id: str) -> int:
    state = hass.states.get(entity_id)
    return int(state.attributes.get(ATTR_SUPPORTED_FEATURES, 0)) if state else 0


def _fields(content: Content) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "summary": content.summary,
        "dtstart": content.start,
        "dtend": content.end,
    }
    if content.description:
        fields["description"] = content.description
    if content.location:
        fields["location"] = content.location
    return fields


def _time(value: date | datetime) -> date | datetime:
    if isinstance(value, datetime) and value.tzinfo is None:
        return value.replace(tzinfo=dt_util.get_default_time_zone())
    return value


class HaCalendarSide:
    """One calendar entity, as a side of a sync pair."""

    def __init__(self, hass: HomeAssistant, entity_id: str) -> None:
        self._hass = hass
        self.entity_id = entity_id

    @property
    def name(self) -> str:
        return calendar_name(self._hass, self.entity_id)

    def _entity(self) -> CalendarEntity:
        component = self._hass.data.get(CALENDAR_DOMAIN)
        entity = component.get_entity(self.entity_id) if component is not None else None
        if entity is None:
            raise SideError(f"{self.entity_id} isn't available")
        return entity

    def _supports(self, feature: CalendarEntityFeature) -> bool:
        return bool(calendar_features(self._hass, self.entity_id) & feature)

    @property
    def can_create(self) -> bool:
        return self._supports(CalendarEntityFeature.CREATE_EVENT)

    @property
    def can_update(self) -> bool:
        return self._supports(CalendarEntityFeature.UPDATE_EVENT)

    @property
    def can_delete(self) -> bool:
        return self._supports(CalendarEntityFeature.DELETE_EVENT)

    async def async_list(self, start: datetime, end: datetime) -> list[Ev]:
        entity = self._entity()
        try:
            events = await entity.async_get_events(self._hass, start, end)
        except Exception as err:
            raise SideError(f"Couldn't read {self.name}: {err}") from err
        return [
            Ev.make(
                Content(
                    summary=event.summary or "",
                    start=_time(event.start),
                    end=_time(event.end),
                    description=event.description or "",
                    location=event.location or "",
                ),
                event.uid,
                event.recurrence_id,
            )
            for event in events
        ]

    async def async_create(self, content: Content) -> None:
        try:
            await self._entity().async_create_event(**_fields(content))
        except SideError:
            raise
        except Exception as err:
            raise SideError(f"Couldn't add {content.summary!r} to {self.name}: {err}") from err

    async def async_update(self, event: Ev, content: Content) -> None:
        if not event.uid:
            raise SideError(f"{self.name} didn't give {content.summary!r} an id to update")
        try:
            await self._entity().async_update_event(
                event.uid, _fields(content), recurrence_id=event.recurrence_id
            )
        except SideError:
            raise
        except Exception as err:
            raise SideError(f"Couldn't update {content.summary!r} in {self.name}: {err}") from err

    async def async_delete(self, event: Ev) -> None:
        if not event.uid:
            raise SideError(f"{self.name} didn't give {event.content.summary!r} an id to delete")
        try:
            await self._entity().async_delete_event(event.uid, recurrence_id=event.recurrence_id)
        except SideError:
            raise
        except Exception as err:
            raise SideError(
                f"Couldn't delete {event.content.summary!r} from {self.name}: {err}"
            ) from err
