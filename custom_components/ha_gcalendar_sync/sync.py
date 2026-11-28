"""Two-way sync between two Google calendars.

Side "a" is the "from" calendar and side "b" the "to" calendar. Each run:

1. Fetches what changed on both sides since the last run (incremental sync
   tokens), or everything on a side that has no valid token (full sync).
2. Drops changes that are just the echo of a write made by an earlier run, by
   comparing a fingerprint of the copied fields with the one saved at write time.
3. Resolves conflicts: if an event and its copy both changed, "a" wins.
4. Applies "a" changes to "b", then "b" changes to "a".

Every copy carries private markers naming the pair and its original, so the link
table can be rebuilt from Google if the saved copy of it is lost.

This module has no Home Assistant imports so it can be tested on its own.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
import hashlib
import json
import logging
import re
from typing import Any, Protocol

from .api import ApiError
from .const import (
    CONF_EXCLUDE,
    CONF_INCLUDE,
    CONF_SKIP_DECLINED,
    CONF_SKIP_PRIVATE,
    DEFAULT_SKIP_DECLINED,
    DEFAULT_SKIP_PRIVATE,
    MARKER_ORIGIN_CAL,
    MARKER_ORIGIN_ID,
    MARKER_PAIR,
)

_LOGGER = logging.getLogger(__name__)

SIDES = ("a", "b")
OTHER = {"a": "b", "b": "a"}
TOMBSTONE_DAYS = 30
BACKFILL_GRACE = timedelta(days=1)

Event = dict[str, Any]


class CalendarApi(Protocol):
    """The calls the engine makes; GoogleCalendarApi implements these."""

    async def async_list_events(
        self, calendar_id: str, sync_token: str | None
    ) -> tuple[list[Event], str | None]: ...

    async def async_insert_event(self, calendar_id: str, body: Event) -> Event: ...

    async def async_patch_event(self, calendar_id: str, event_id: str, body: Event) -> Event: ...

    async def async_delete_event(self, calendar_id: str, event_id: str) -> None: ...


# --------------------------------------------------------------------------- filters


def _keywords(value: str | None) -> tuple[str, ...]:
    return tuple(word.strip().casefold() for word in (value or "").split(",") if word.strip())


@dataclass(frozen=True)
class Filters:
    """Which original events get copied. Copies always sync back."""

    include: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()
    skip_private: bool = False
    skip_declined: bool = False

    @classmethod
    def from_options(cls, options: dict[str, Any]) -> Filters:
        return cls(
            include=_keywords(options.get(CONF_INCLUDE)),
            exclude=_keywords(options.get(CONF_EXCLUDE)),
            skip_private=bool(options.get(CONF_SKIP_PRIVATE, DEFAULT_SKIP_PRIVATE)),
            skip_declined=bool(options.get(CONF_SKIP_DECLINED, DEFAULT_SKIP_DECLINED)),
        )

    def allows(self, item: Event) -> bool:
        title = (item.get("summary") or "").casefold()
        if self.include and not any(word in title for word in self.include):
            return False
        if any(word in title for word in self.exclude):
            return False
        if self.skip_private and item.get("visibility") in ("private", "confidential"):
            return False
        return not (
            self.skip_declined
            and any(
                attendee.get("self") and attendee.get("responseStatus") == "declined"
                for attendee in item.get("attendees", [])
            )
        )


# ------------------------------------------------------------------ event content


def build_body(item: Event, *, instance: bool) -> Event:
    """The fields copied between calendars, with Google's defaults filled in.

    Attendees, conferencing and attachments are deliberately not copied: copying
    attendees would send them a second set of invitations.
    """
    reminders = item.get("reminders") or {}
    if reminders.get("useDefault", True) and not reminders.get("overrides"):
        reminders = {"useDefault": True}
    else:
        reminders = {
            "useDefault": False,
            "overrides": sorted(
                reminders.get("overrides", []),
                key=lambda r: (r.get("method", ""), r.get("minutes", 0)),
            ),
        }
    body: Event = {
        "summary": item.get("summary", ""),
        "description": item.get("description", ""),
        "location": item.get("location", ""),
        "start": item.get("start"),
        "end": item.get("end"),
        "colorId": item.get("colorId"),
        "transparency": item.get("transparency", "opaque"),
        "visibility": item.get("visibility", "default"),
        "status": item.get("status", "confirmed"),
        "reminders": reminders,
    }
    if not instance and item.get("recurrence"):
        body["recurrence"] = list(item["recurrence"])
    return body


def _norm_time(value: Event | None, *, keep_zone: bool) -> Event:
    """Compare instants, not how a calendar happens to format them."""
    if not value:
        return {}
    out: Event = {}
    if "date" in value:
        out["date"] = value["date"]
    if "dateTime" in value:
        try:
            moment = datetime.fromisoformat(value["dateTime"])
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=UTC)
            out["dateTime"] = moment.astimezone(UTC).isoformat()
        except ValueError:
            out["dateTime"] = value["dateTime"]
    if keep_zone and value.get("timeZone"):
        out["timeZone"] = value["timeZone"]
    return out


def fingerprint(item: Event) -> str:
    """A hash of the copied fields that's equal for an event and its copy."""
    body = build_body(item, instance="recurringEventId" in item)
    recurring = bool(body.get("recurrence"))
    body["start"] = _norm_time(body["start"], keep_zone=recurring)
    body["end"] = _norm_time(body["end"], keep_zone=recurring)
    raw = json.dumps(body, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


_UNTIL = re.compile(r"UNTIL=(\d{8})")


def _parse_end(item: Event) -> datetime | None:
    end = item.get("end") or {}
    try:
        if "dateTime" in end:
            moment = datetime.fromisoformat(end["dateTime"])
            return moment if moment.tzinfo else moment.replace(tzinfo=UTC)
        if "date" in end:
            return datetime.fromisoformat(end["date"]).replace(tzinfo=UTC)
    except ValueError:
        return None
    return None


def is_current(item: Event, since: datetime) -> bool:
    """Whether a full sync should copy this event (it hasn't already finished)."""
    if item.get("recurrence"):
        for rule in item["recurrence"]:
            match = _UNTIL.search(rule)
            if (
                match
                and datetime.strptime(match.group(1), "%Y%m%d").replace(tzinfo=UTC)
                < since - BACKFILL_GRACE
            ):
                return False
        return True
    end = _parse_end(item)
    return end is None or end >= since


# ------------------------------------------------------------------------- state


@dataclass
class Link:
    """An original event and its copy. For occurrences, `parent` is the master's a-id."""

    a: str
    b: str
    origin: str
    parent: str | None = None
    fp_a: str | None = None
    fp_b: str | None = None
    deleted: float | None = None

    @classmethod
    def make(cls, src: str, src_id: str, dst_id: str, **kwargs: Any) -> Link:
        if src == "a":
            return cls(a=src_id, b=dst_id, **kwargs)
        return cls(a=dst_id, b=src_id, **kwargs)

    def event_id(self, side: str) -> str:
        return self.a if side == "a" else self.b

    def fp(self, side: str) -> str | None:
        return self.fp_a if side == "a" else self.fp_b

    def set_fp(self, side: str, value: str | None) -> None:
        if side == "a":
            self.fp_a = value
        else:
            self.fp_b = value


class SyncState:
    """Sync tokens, links and push channels; saved between runs."""

    def __init__(
        self,
        tokens: dict[str, str | None] | None = None,
        links: list[Link] | None = None,
        channels: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        self.tokens: dict[str, str | None] = dict(tokens or {})
        self.channels: dict[str, dict[str, Any]] = dict(channels or {})
        self._by: dict[str, dict[str, Link]] = {"a": {}, "b": {}}
        for link in links or []:
            self.add(link)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SyncState:
        return cls(
            tokens=data.get("tokens"),
            links=[Link(**raw) for raw in data.get("links", [])],
            channels=data.get("channels"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "tokens": self.tokens,
            "links": [asdict(link) for link in self.links],
            "channels": self.channels,
        }

    @property
    def links(self) -> list[Link]:
        return list(self._by["a"].values())

    @property
    def active_count(self) -> int:
        return sum(1 for link in self.links if link.deleted is None and link.parent is None)

    def get(self, side: str, event_id: str | None) -> Link | None:
        if event_id is None:
            return None
        return self._by[side].get(event_id)

    def add(self, link: Link) -> None:
        for side in SIDES:
            old = self._by[side].get(link.event_id(side))
            if old is not None and old is not link:
                self.remove(old)
        self._by["a"][link.a] = link
        self._by["b"][link.b] = link

    def remove(self, link: Link) -> None:
        for side in SIDES:
            if self._by[side].get(link.event_id(side)) is link:
                del self._by[side][link.event_id(side)]

    def children(self, parent: Link) -> list[Link]:
        return [link for link in self.links if link.parent == parent.a]

    def prune(self, before: float) -> None:
        for link in self.links:
            if link.deleted is not None and link.deleted < before:
                self.remove(link)


# ------------------------------------------------------------------------ engine


@dataclass
class SyncResult:
    created: int = 0
    updated: int = 0
    deleted: int = 0
    errors: int = 0
    full_sync: list[str] = field(default_factory=list)


class SyncEngine:
    """One sync run over a pair of calendars."""

    def __init__(
        self,
        state: SyncState,
        apis: dict[str, CalendarApi],
        calendars: dict[str, str],
        pair_id: str,
        filters: Filters,
        *,
        now: datetime | None = None,
    ) -> None:
        self._state = state
        self._apis = apis
        self._cal = calendars
        self._pair = pair_id
        self._filters = filters
        self._now = now or datetime.now(UTC)
        self._since = self._now - BACKFILL_GRACE
        self._touched: set[int] = set()
        self.result = SyncResult()

    async def async_run(self) -> SyncResult:
        changes: dict[str, list[Event]] = {}
        next_tokens: dict[str, str | None] = {}
        full: dict[str, bool] = {}
        for side in SIDES:
            token = self._state.tokens.get(side)
            try:
                items, next_token = await self._apis[side].async_list_events(self._cal[side], token)
            except ApiError as err:
                if token is None or err.status != 410:
                    raise
                _LOGGER.info("Google asked for a full resync of %s", self._cal[side])
                token = None
                items, next_token = await self._apis[side].async_list_events(self._cal[side], None)
            changes[side] = items
            next_tokens[side] = next_token
            full[side] = token is None
            if full[side]:
                self.result.full_sync.append(side)
                for item in items:
                    if "recurringEventId" not in item:
                        self._relink(side, item)

        pending = {
            side: [item for item in changes[side] if not self._unchanged(side, item)]
            for side in SIDES
        }

        # "a" wins: drop "b" changes to events whose original/copy also changed in "a".
        changed_a = {item["id"] for item in pending["a"]}
        kept_b = []
        for item in pending["b"]:
            link = self._state.get("b", item["id"])
            if link is not None and link.a in changed_a:
                _LOGGER.debug("Conflict on %s; keeping the 'from' calendar's version", link.a)
                continue
            kept_b.append(item)
        pending["b"] = kept_b

        for side in SIDES:
            # Masters before occurrences, so an occurrence's master is already linked.
            for item in sorted(pending[side], key=lambda i: "recurringEventId" in i):
                await self._apply_safely(side, item, backfill=full[side])

        for side in SIDES:
            if full[side]:
                await self._mirror_missing(side, {item["id"] for item in changes[side]})

        self._state.tokens = next_tokens
        self._state.prune((self._now - timedelta(days=TOMBSTONE_DAYS)).timestamp())
        return self.result

    # ----------------------------------------------------------------- helpers

    def _marker(self, item: Event) -> dict[str, Any] | None:
        private = (item.get("extendedProperties") or {}).get("private") or {}
        if private.get(MARKER_PAIR) != self._pair:
            return None
        return private

    def _relink(self, side: str, item: Event) -> Link | None:
        """Link a copy found in Google to its original, using its markers."""
        marker = self._marker(item)
        if marker is None:
            return None
        origin = OTHER[side]
        origin_id = marker.get(MARKER_ORIGIN_ID)
        if marker.get(MARKER_ORIGIN_CAL) != self._cal[origin] or not origin_id:
            return None
        existing = self._state.get(side, item["id"])
        if existing is not None and existing.deleted is None:
            return existing
        rival = self._state.get(origin, origin_id)
        if rival is not None and rival.deleted is None:
            return None  # the original already has another copy; this one's a duplicate
        link = Link.make(side, item["id"], origin_id, origin=origin)
        link.set_fp(side, fingerprint(item))
        self._state.add(link)
        return link

    def _unchanged(self, side: str, item: Event) -> bool:
        """True for echoes of our own writes and edits to fields we don't copy."""
        link = self._state.get(side, item["id"])
        if link is None:
            return False
        if link.deleted is not None:
            return item.get("status") == "cancelled"
        if item.get("status") == "cancelled":
            return False
        return fingerprint(item) == link.fp(side)

    async def _apply_safely(self, src: str, item: Event, *, backfill: bool) -> None:
        try:
            await self._apply(src, item, backfill=backfill)
        except ApiError as err:
            if err.retryable:
                raise
            # e.g. 403 on an invite you don't organise, or 404: skip just this event.
            self.result.errors += 1
            _LOGGER.warning(
                "Couldn't sync event %r (%s) from %s: %s",
                item.get("summary", ""),
                item["id"],
                self._cal[src],
                err,
            )

    def _occurrence_id(self, parent: Link, src: str, item: Event) -> str:
        # Occurrence ids are "<master id>_<original start>"; keep the suffix.
        dst = OTHER[src]
        return parent.event_id(dst) + item["id"][len(item["recurringEventId"]) :]

    async def _apply(self, src: str, item: Event, *, backfill: bool) -> None:
        dst = OTHER[src]
        api, cal = self._apis[dst], self._cal[dst]
        event_id = item["id"]
        parent_id = item.get("recurringEventId")
        link = self._state.get(src, event_id)

        if item.get("status") == "cancelled":
            await self._apply_cancel(src, item, link)
            return

        if link is None and parent_id is None and self._marker(item) is not None:
            # A copy we made but lost track of: relink it, never copy it back.
            self._relink(src, item)
            return
        if item.get("eventType", "default") != "default":
            return  # out of office, focus time, birthdays etc. can't be copied as-is

        parent = self._state.get(src, parent_id) if parent_id else None
        if parent_id and (parent is None or parent.deleted is not None):
            return  # the series isn't mirrored

        active = link is not None and link.deleted is None
        is_copy = (active and link.origin != src) or (parent is not None and parent.origin != src)
        wanted = is_copy or self._filters.allows(item)
        fp = fingerprint(item)

        if active:
            if not wanted:
                await self._delete_copy(dst, link)
                return
            if fp == link.fp(dst):
                link.set_fp(src, fp)  # already identical; nothing to write
                return
            resp = await api.async_patch_event(
                cal, link.event_id(dst), build_body(item, instance=parent_id is not None)
            )
            link.set_fp(src, fp)
            link.set_fp(dst, fingerprint(resp))
            self._touched.add(id(link))
            self.result.updated += 1
            return

        if link is not None:
            self._state.remove(link)  # a deleted event came back
        if not wanted or (backfill and not is_current(item, self._since)):
            return

        if parent is not None:
            resp = await api.async_patch_event(
                cal, self._occurrence_id(parent, src, item), build_body(item, instance=True)
            )
            new = Link.make(src, event_id, resp["id"], origin=parent.origin, parent=parent.a)
            self.result.updated += 1
        else:
            body = build_body(item, instance=False)
            body["extendedProperties"] = {
                "private": {
                    MARKER_PAIR: self._pair,
                    MARKER_ORIGIN_CAL: self._cal[src],
                    MARKER_ORIGIN_ID: event_id,
                }
            }
            resp = await api.async_insert_event(cal, body)
            new = Link.make(src, event_id, resp["id"], origin=src)
            self.result.created += 1
        new.set_fp(src, fp)
        new.set_fp(dst, fingerprint(resp))
        self._state.add(new)
        self._touched.add(id(new))

    async def _apply_cancel(self, src: str, item: Event, link: Link | None) -> None:
        dst = OTHER[src]
        if link is not None:
            if link.deleted is None:
                await self._delete_copy(dst, link)
            return
        parent_id = item.get("recurringEventId")
        parent = self._state.get(src, parent_id) if parent_id else None
        if parent is None or parent.deleted is not None:
            return
        target = self._occurrence_id(parent, src, item)
        await self._apis[dst].async_delete_event(self._cal[dst], target)
        self._state.add(
            Link.make(
                src,
                item["id"],
                target,
                origin=parent.origin,
                parent=parent.a,
                deleted=self._now.timestamp(),
            )
        )
        self.result.deleted += 1

    async def _delete_copy(self, dst: str, link: Link) -> None:
        """Delete link's event on side dst, leaving a tombstone to swallow the echo."""
        await self._apis[dst].async_delete_event(self._cal[dst], link.event_id(dst))
        stamp = self._now.timestamp()
        link.deleted = stamp
        if link.parent is None:
            for child in self._state.children(link):
                child.deleted = stamp
        self._touched.add(id(link))
        self.result.deleted += 1

    async def _mirror_missing(self, side: str, present: set[str]) -> None:
        """After a full sync, events that vanished from `side` are deleted opposite."""
        for link in self._state.links:
            if (
                link.deleted is not None
                or link.parent is not None
                or id(link) in self._touched
                or link.event_id(side) in present
            ):
                continue
            try:
                await self._delete_copy(OTHER[side], link)
            except ApiError as err:
                if err.retryable:
                    raise
                self.result.errors += 1
                _LOGGER.warning("Couldn't delete %s: %s", link.event_id(OTHER[side]), err)
