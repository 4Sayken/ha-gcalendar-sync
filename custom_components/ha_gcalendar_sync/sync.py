"""Sync events between two calendars.

Side "a" is the "from" calendar and side "b" the "to" calendar. Each run looks
at the events in a window (today to N days ahead) on both sides and:

1. Matches each saved link (original ↔ copy) to the events found.
2. Deletes copies whose original is gone or no longer selected.
3. Copies changes across. One-way: the original always wins, so edits made to a
   copy are put back. Two-way: whichever side changed is copied to the other,
   and if both changed, side "a" wins.
4. Copies selected events that have no copy yet. In two-way mode this also
   happens from "b" to "a".

Calendars don't return anything to say which event a new copy became, so a copy
is found on the next run by its content. Repeating events are copied as one
event per occurrence.

This module has no Home Assistant imports so it can be tested on its own.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
import hashlib
import json
import logging
import re
from typing import Any, Protocol

_LOGGER = logging.getLogger(__name__)

SIDES = ("a", "b")
OTHER = {"a": "b", "b": "a"}
MODE_ALL = "all"
MODE_SELECTED = "selected"


class SideError(Exception):
    """A calendar couldn't be read or written."""


def iso(value: date | datetime) -> str:
    """A comparable string for a date or an instant."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC).isoformat()
    return value.isoformat()


@dataclass(frozen=True)
class Content:
    """The parts of an event that get copied."""

    summary: str
    start: date | datetime
    end: date | datetime
    description: str = ""
    location: str = ""

    def fp(self) -> str:
        raw = json.dumps(
            [self.summary, self.description, self.location, iso(self.start), iso(self.end)],
            ensure_ascii=False,
        )
        return hashlib.sha256(raw.encode()).hexdigest()[:32]


@dataclass(frozen=True)
class Ev:
    """One event (or one occurrence of a repeating event) on a calendar."""

    key: str
    content: Content
    uid: str | None = None
    recurrence_id: str | None = None

    @property
    def series(self) -> str:
        """Same for every occurrence of a repeating event."""
        return self.uid or self.key

    @classmethod
    def make(cls, content: Content, uid: str | None, recurrence_id: str | None = None) -> Ev:
        if uid:
            key = f"{uid}|{recurrence_id}" if recurrence_id else uid
        else:
            key = f"{content.summary}|{iso(content.start)}"
        return cls(key=key, content=content, uid=uid, recurrence_id=recurrence_id)


class Side(Protocol):
    """One calendar. HaCalendarSide wraps a Home Assistant calendar entity."""

    name: str

    @property
    def can_create(self) -> bool: ...

    @property
    def can_update(self) -> bool: ...

    @property
    def can_delete(self) -> bool: ...

    async def async_list(self, start: datetime, end: datetime) -> list[Ev]: ...

    async def async_create(self, content: Content) -> None: ...

    async def async_update(self, event: Ev, content: Content) -> None: ...

    async def async_delete(self, event: Ev) -> None: ...


# ---------------------------------------------------------------------- selection


def keywords(value: str | None) -> tuple[str, ...]:
    return tuple(word.strip().casefold() for word in (value or "").split(",") if word.strip())


def strip_tag(text: str, tag: str) -> str:
    if not tag or not text:
        return text
    text = re.sub(re.escape(tag), "", text, flags=re.IGNORECASE)
    return re.sub(r"[ \t]{2,}", " ", text).strip()


@dataclass(frozen=True)
class Selection:
    """Which events get copied."""

    mode: str = MODE_ALL
    picked: frozenset[str] = frozenset()
    tag: str = ""
    include: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()

    def allows(self, event: Ev, *, use_picks: bool = True) -> bool:
        title = event.content.summary.casefold()
        if any(word in title for word in self.exclude):
            return False
        if self.mode == MODE_ALL:
            return True
        if use_picks and (event.series in self.picked or event.key in self.picked):
            return True
        text = f"{title}\n{event.content.description.casefold()}"
        if self.tag and self.tag.casefold() in text:
            return True
        return any(word in title for word in self.include)


# -------------------------------------------------------------------------- state


@dataclass
class Link:
    """An original and its copy.

    A key of None on the copy side with `pending` set means the copy was just
    created and will be found by its content (`pending` is its fingerprint).
    A fingerprint of None means "take what's there next time" (after a write).
    """

    origin: str
    a: str | None = None
    b: str | None = None
    fp_a: str | None = None
    fp_b: str | None = None
    pending: str | None = None
    misses: int = 0
    end: str = ""

    def key(self, side: str) -> str | None:
        return self.a if side == "a" else self.b

    def set_key(self, side: str, value: str | None) -> None:
        if side == "a":
            self.a = value
        else:
            self.b = value

    def fp(self, side: str) -> str | None:
        return self.fp_a if side == "a" else self.fp_b

    def set_fp(self, side: str, value: str | None) -> None:
        if side == "a":
            self.fp_a = value
        else:
            self.fp_b = value


@dataclass
class SyncState:
    links: list[Link] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SyncState:
        return cls(links=[Link(**raw) for raw in data.get("links", [])])

    def to_dict(self) -> dict[str, Any]:
        return {"links": [asdict(link) for link in self.links]}

    @property
    def linked_count(self) -> int:
        return len(self.links)


@dataclass
class SyncResult:
    created: int = 0
    updated: int = 0
    deleted: int = 0
    errors: int = 0


# ------------------------------------------------------------------------- engine


class SyncEngine:
    """One sync run over a pair of calendars."""

    def __init__(
        self,
        state: SyncState,
        sides: dict[str, Side],
        selection: Selection,
        *,
        two_way: bool,
        start: datetime,
        end: datetime,
    ) -> None:
        self._state = state
        self._sides = sides
        self._selection = selection
        self._two_way = two_way
        self._start = start
        self._end = end
        self._events: dict[str, dict[str, Ev]] = {}
        self._claimed: dict[str, set[str]] = {side: set() for side in SIDES}
        self.result = SyncResult()

    async def async_run(self) -> SyncResult:
        for side in SIDES:
            events = await self._sides[side].async_list(self._start, self._end)
            self._events[side] = {event.key: event for event in events}
        self._check_not_empty()

        for link in self._state.links:
            for side in SIDES:
                if (key := link.key(side)) is not None:
                    self._claimed[side].add(key)
        for link in self._state.links:
            if link.pending is not None:
                copy_side = OTHER[link.origin]
                if match := self._find(copy_side, link.pending):
                    link.set_key(copy_side, match.key)
                    link.set_fp(copy_side, match.content.fp())
                    link.pending = None
                    link.misses = 0
                    self._claimed[copy_side].add(match.key)

        for link in list(self._state.links):
            await self._safely(self._process, link)

        for side in SIDES if self._two_way else ("a",):
            for event in list(self._events[side].values()):
                if event.key not in self._claimed[side]:
                    await self._safely(self._copy_new, side, event)
        return self.result

    # -------------------------------------------------------------- helpers

    def _check_not_empty(self) -> None:
        """Refuse to act on a calendar that suddenly returned nothing.

        A calendar that failed to load can look empty, and acting on that would
        delete every copy (or, two-way, every original). Deleting a single last
        event is still allowed. An empty one-way target is harmless: copies are
        simply made again.
        """
        window_start = iso(self._start)
        for side in SIDES:
            if self._events[side]:
                continue
            expected = sum(
                1
                for link in self._state.links
                if link.key(side) is not None
                and link.end >= window_start
                and (link.origin == side or self._two_way)
            )
            if expected >= 2:
                raise SideError(
                    f"{self._sides[side].name} returned no events, so nothing was changed"
                )

    async def _safely(self, func: Any, *args: Any) -> None:
        try:
            await func(*args)
        except SideError as err:
            self.result.errors += 1
            _LOGGER.warning("Couldn't sync an event: %s", err)

    def _find(self, side: str, fingerprint: str) -> Ev | None:
        for event in self._events[side].values():
            if event.key not in self._claimed[side] and event.content.fp() == fingerprint:
                return event
        return None

    def _allows(self, side: str, event: Ev) -> bool:
        return self._selection.allows(event, use_picks=side == "a")

    def _copy_content(self, original: Ev) -> Content:
        content = original.content
        if self._two_way or not self._selection.tag:
            return content
        return Content(
            summary=strip_tag(content.summary, self._selection.tag),
            start=content.start,
            end=content.end,
            description=strip_tag(content.description, self._selection.tag),
            location=content.location,
        )

    def _remove(self, link: Link) -> None:
        if link in self._state.links:
            self._state.links.remove(link)

    async def _delete(self, side: str, event: Ev) -> None:
        if not self._sides[side].can_delete:
            _LOGGER.info("%s doesn't allow deleting events", self._sides[side].name)
            return
        await self._sides[side].async_delete(event)
        self.result.deleted += 1

    async def _create_copy(self, link: Link, origin: str, original: Ev) -> None:
        copy_side = OTHER[origin]
        side = self._sides[copy_side]
        if not side.can_create:
            raise SideError(f"{side.name} doesn't allow adding events")
        content = self._copy_content(original)
        await side.async_create(content)
        link.set_key(copy_side, None)
        link.set_fp(copy_side, None)
        link.set_fp(origin, original.content.fp())
        link.pending = content.fp()
        link.misses = 0
        self.result.created += 1

    async def _copy_new(self, side: str, event: Ev) -> None:
        if not self._allows(side, event):
            return
        copy_side = OTHER[side]
        link = Link(origin=side, end=iso(event.content.end))
        link.set_key(side, event.key)
        self._claimed[side].add(event.key)
        if match := self._find(copy_side, self._copy_content(event).fp()):
            # Already there (copied by hand, or our saved links were lost).
            link.set_key(copy_side, match.key)
            link.set_fp(side, event.content.fp())
            link.set_fp(copy_side, match.content.fp())
            self._claimed[copy_side].add(match.key)
            self._state.links.append(link)
            return
        await self._create_copy(link, side, event)
        self._state.links.append(link)

    async def _process(self, link: Link) -> None:
        origin = link.origin
        copy_side = OTHER[origin]
        if link.end and link.end < iso(self._start):
            self._remove(link)  # finished: forget it, leave both events alone
            return
        orig_key, copy_key = link.key(origin), link.key(copy_side)
        original = self._events[origin].get(orig_key) if orig_key else None
        copy = self._events[copy_side].get(copy_key) if copy_key else None

        if original is None:
            if copy is not None:
                await self._delete(copy_side, copy)
            self._remove(link)
            return
        link.end = iso(original.content.end)

        if not self._allows(origin, original):
            if copy is not None:
                await self._delete(copy_side, copy)
            self._remove(link)
            return

        if copy is None:
            if copy_key is not None and self._two_way:
                # The copy was deleted, which in two-way sync deletes the original.
                await self._delete(origin, original)
                self._remove(link)
                return
            if link.pending is not None and link.misses < 1:
                link.misses += 1  # give a slow calendar one more run to show it
                return
            await self._create_copy(link, origin, original)
            return

        fp_orig, fp_copy = original.content.fp(), copy.content.fp()
        if link.fp(origin) is None:
            link.set_fp(origin, fp_orig)
        if link.fp(copy_side) is None:
            link.set_fp(copy_side, fp_copy)
        orig_changed = fp_orig != link.fp(origin)
        copy_changed = fp_copy != link.fp(copy_side)
        if not orig_changed and not copy_changed:
            return

        if orig_changed and copy_changed:
            source = "a" if self._two_way else origin
        elif orig_changed:
            source = origin
        else:
            source = copy_side if self._two_way else origin  # one-way puts edits back

        if source == origin:
            content, target, dest, is_copy = self._copy_content(original), copy, copy_side, True
        else:
            content, target, dest, is_copy = copy.content, original, origin, False

        if content.fp() != target.content.fp():
            await self._write(link, dest, target, content, is_copy=is_copy)
        else:
            link.set_fp(dest, target.content.fp())  # already the same
        link.set_fp(source, fp_orig if source == origin else fp_copy)

    async def _write(
        self, link: Link, dest: str, target: Ev, content: Content, *, is_copy: bool
    ) -> None:
        side = self._sides[dest]
        if side.can_update:
            await side.async_update(target, content)
            link.set_fp(dest, None)
        elif is_copy and side.can_delete and side.can_create:
            await side.async_delete(target)
            await side.async_create(content)
            link.set_key(dest, None)
            link.set_fp(dest, None)
            link.pending = content.fp()
            link.misses = 0
        else:
            raise SideError(f"{side.name} doesn't allow changing events")
        self.result.updated += 1
