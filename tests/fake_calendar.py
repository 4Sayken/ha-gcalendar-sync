"""An in-memory calendar for testing the sync engine without Home Assistant."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
import itertools

from custom_components.ha_gcalendar_sync.sync import Content, Ev, SideError, iso

_ids = itertools.count(1)


class FakeSide:
    def __init__(
        self,
        name: str,
        *,
        create: bool = True,
        update: bool = True,
        delete: bool = True,
    ) -> None:
        self.name = name
        self.can_create = create
        self.can_update = update
        self.can_delete = delete
        self.events: dict[str, Ev] = {}
        self.writes = 0
        self.broken = False
        self.hide_new = 0  # how many runs a new event stays invisible

    # What a person does in the calendar app --------------------------------

    def add(self, summary: str, start: datetime, end: datetime, **extra: str) -> Ev:
        uid = f"{self.name}-{next(_ids)}"
        event = Ev.make(Content(summary=summary, start=start, end=end, **extra), uid)
        self.events[event.key] = event
        return event

    def add_occurrence(self, uid: str, summary: str, start: datetime, end: datetime) -> Ev:
        event = Ev.make(Content(summary=summary, start=start, end=end), uid, iso(start))
        self.events[event.key] = event
        return event

    def edit(self, key: str, **changes) -> None:
        event = self.events[key]
        self.events[key] = replace(event, content=replace(event.content, **changes))

    def remove(self, key: str) -> None:
        del self.events[key]

    def find(self, summary: str) -> Ev | None:
        return next((e for e in self.events.values() if e.content.summary == summary), None)

    # The Side protocol -------------------------------------------------------

    async def async_list(self, start: datetime, end: datetime) -> list[Ev]:
        if self.broken:
            return []
        return [
            e
            for e in self.events.values()
            if iso(e.content.end) > iso(start) and iso(e.content.start) < iso(end)
        ]

    async def async_create(self, content: Content) -> None:
        if not self.can_create:
            raise SideError("read-only")
        self.writes += 1
        event = Ev.make(content, f"{self.name}-{next(_ids)}")
        self.events[event.key] = event

    async def async_update(self, event: Ev, content: Content) -> None:
        if not self.can_update:
            raise SideError("no updates")
        self.writes += 1
        self.events[event.key] = replace(event, content=content)

    async def async_delete(self, event: Ev) -> None:
        self.writes += 1
        self.events.pop(event.key, None)
