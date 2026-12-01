"""Fixtures for HA Gcalendar Sync tests."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
import uuid

from homeassistant.components.calendar import CalendarEntity, CalendarEntityFeature, CalendarEvent
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    setup_test_component_platform,
)

from custom_components.ha_gcalendar_sync.const import (
    CONF_MODE,
    CONF_PICKED,
    CONF_SOURCE,
    CONF_TARGET,
    CONF_TWO_WAY,
    DOMAIN,
)

WRITABLE = (
    CalendarEntityFeature.CREATE_EVENT
    | CalendarEntityFeature.UPDATE_EVENT
    | CalendarEntityFeature.DELETE_EVENT
)


class MockCalendar(CalendarEntity):
    """An in-memory calendar entity."""

    _attr_has_entity_name = False

    def __init__(self, name: str, *, writable: bool = True) -> None:
        self._attr_name = name
        self._attr_unique_id = name
        self._attr_supported_features = WRITABLE if writable else CalendarEntityFeature(0)
        self.events: list[CalendarEvent] = []

    @property
    def event(self) -> CalendarEvent | None:
        return None

    def add(self, summary: str, days: float, hours: float = 1, **extra: Any) -> CalendarEvent:
        start = dt_util.start_of_local_day() + timedelta(days=days, hours=9)
        event = CalendarEvent(
            summary=summary,
            start=start,
            end=start + timedelta(hours=hours),
            uid=uuid.uuid4().hex,
            **extra,
        )
        self.events.append(event)
        return event

    def summaries(self) -> list[str]:
        return sorted(event.summary for event in self.events)

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        return [
            event
            for event in self.events
            if event.start_datetime_local < end_date and event.end_datetime_local > start_date
        ]

    async def async_create_event(self, **kwargs: Any) -> None:
        self.events.append(
            CalendarEvent(
                summary=kwargs["summary"],
                start=kwargs["dtstart"],
                end=kwargs["dtend"],
                description=kwargs.get("description"),
                location=kwargs.get("location"),
                uid=uuid.uuid4().hex,
            )
        )

    async def async_update_event(
        self,
        uid: str,
        event: dict[str, Any],
        recurrence_id: str | None = None,
        recurrence_range: str | None = None,
    ) -> None:
        for index, existing in enumerate(self.events):
            if existing.uid == uid:
                self.events[index] = CalendarEvent(
                    summary=event["summary"],
                    start=event["dtstart"],
                    end=event["dtend"],
                    description=event.get("description"),
                    location=event.get("location"),
                    uid=uid,
                )

    async def async_delete_event(
        self,
        uid: str,
        recurrence_id: str | None = None,
        recurrence_range: str | None = None,
    ) -> None:
        self.events = [event for event in self.events if event.uid != uid]


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load integrations from custom_components."""


@pytest.fixture
def work() -> MockCalendar:
    return MockCalendar("Work", writable=False)


@pytest.fixture
def kids() -> MockCalendar:
    return MockCalendar("Kids")


@pytest.fixture
async def calendars(hass: HomeAssistant, work: MockCalendar, kids: MockCalendar) -> None:
    """calendar.work (read-only, like a Remote Calendar) and calendar.kids (writable)."""
    setup_test_component_platform(hass, "calendar", [work, kids])
    assert await async_setup_component(hass, "calendar", {"calendar": {"platform": "test"}})
    await hass.async_block_till_done()


def make_entry(hass: HomeAssistant, **options: Any) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        title="Work → Kids",
        unique_id="calendar.kids|calendar.work",
        data={CONF_SOURCE: "calendar.work", CONF_TARGET: "calendar.kids"},
        options={CONF_TWO_WAY: False, CONF_MODE: "all", CONF_PICKED: [], **options},
    )
    entry.add_to_hass(hass)
    return entry
