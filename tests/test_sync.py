"""Sync engine tests against an in-memory Google Calendar."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest

from custom_components.ha_gcalendar_sync.const import (
    MARKER_ORIGIN_CAL,
    MARKER_ORIGIN_ID,
    MARKER_PAIR,
)
from custom_components.ha_gcalendar_sync.sync import (
    Filters,
    SyncEngine,
    SyncResult,
    SyncState,
    fingerprint,
)

from .fake_google import FakeApi, FakeCalendar

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
BRISBANE = timezone(timedelta(hours=10))
PAIR = "A|B"


def at(days: float, hours: float = 1) -> dict[str, Any]:
    start = (NOW + timedelta(days=days)).astimezone(BRISBANE)
    end = start + timedelta(hours=hours)
    return {"start": {"dateTime": start.isoformat()}, "end": {"dateTime": end.isoformat()}}


class Pair:
    def __init__(self, *, utc_b: bool = False, filters: Filters | None = None) -> None:
        self.a = FakeCalendar("A")
        self.b = FakeCalendar("B", utc_times=utc_b)
        self.api = FakeApi(self.a, self.b)
        self.state = SyncState()
        self.filters = filters or Filters()

    async def run(self) -> SyncResult:
        engine = SyncEngine(
            self.state,
            {"a": self.api, "b": self.api},
            {"a": "A", "b": "B"},
            PAIR,
            self.filters,
            now=NOW,
        )
        return await engine.async_run()

    async def settle(self) -> None:
        """Run until nothing more is written (echoes are swallowed)."""
        await self.run()
        writes = self.api.writes
        await self.run()
        assert self.api.writes == writes, "a second run wrote again: echo not detected"

    def copy_of(self, cal: FakeCalendar, origin_id: str) -> dict[str, Any] | None:
        for event in cal.live():
            private = event.get("extendedProperties", {}).get("private", {})
            if private.get(MARKER_ORIGIN_ID) == origin_id:
                return event
        return None


@pytest.fixture
def pair() -> Pair:
    return Pair()


async def test_backfill_copies_current_events_both_ways(pair: Pair) -> None:
    dentist = pair.a.add(summary="Dentist", location="Clinic", **at(3))
    pair.a.add(summary="Last month", **at(-30))
    soccer = pair.b.add(summary="Soccer", **at(1))

    result = await pair.run()

    assert result.created == 2
    copy = pair.copy_of(pair.b, dentist)
    assert copy is not None
    assert copy["summary"] == "Dentist"
    assert copy["location"] == "Clinic"
    assert copy["extendedProperties"]["private"] == {
        MARKER_PAIR: PAIR,
        MARKER_ORIGIN_CAL: "A",
        MARKER_ORIGIN_ID: dentist,
    }
    assert pair.copy_of(pair.a, soccer)["summary"] == "Soccer"
    assert len(pair.b.live()) == 2  # the finished event wasn't copied
    assert len(pair.a.live()) == 3


async def test_second_run_writes_nothing(pair: Pair) -> None:
    pair.a.add(summary="Dentist", **at(3))
    pair.b.add(summary="Soccer", **at(1))
    await pair.settle()


async def test_edits_flow_both_ways(pair: Pair) -> None:
    dentist = pair.a.add(summary="Dentist", **at(3))
    await pair.settle()

    pair.a.edit(dentist, summary="Dentist (moved)", **at(4))
    await pair.settle()
    copy = pair.copy_of(pair.b, dentist)
    assert copy["summary"] == "Dentist (moved)"
    assert fingerprint(copy) == fingerprint(pair.a.events[dentist])

    pair.b.edit(copy["id"], description="Bring referral")
    await pair.settle()
    assert pair.a.events[dentist]["description"] == "Bring referral"


async def test_deletes_flow_both_ways(pair: Pair) -> None:
    dentist = pair.a.add(summary="Dentist", **at(3))
    soccer = pair.b.add(summary="Soccer", **at(1))
    await pair.settle()
    soccer_copy = pair.copy_of(pair.a, soccer)

    pair.a.remove(dentist)
    await pair.settle()
    assert pair.copy_of(pair.b, dentist) is None

    # Deleting a copy deletes the original too: it's a two-way sync.
    pair.a.remove(soccer_copy["id"])
    await pair.settle()
    assert pair.b.events[soccer]["status"] == "cancelled"
    assert pair.state.active_count == 0


async def test_conflict_from_calendar_wins(pair: Pair) -> None:
    dentist = pair.a.add(summary="Dentist", **at(3))
    await pair.settle()
    copy_id = pair.copy_of(pair.b, dentist)["id"]

    pair.a.edit(dentist, summary="From A")
    pair.b.edit(copy_id, summary="From B")
    await pair.settle()

    assert pair.a.events[dentist]["summary"] == "From A"
    assert pair.b.events[copy_id]["summary"] == "From A"


async def test_filters() -> None:
    pair = Pair(filters=Filters(exclude=("secret",), skip_private=True, skip_declined=True))
    keep = pair.a.add(summary="Dentist", **at(3))
    pair.a.add(summary="Secret party", **at(3))
    pair.a.add(summary="Payday", visibility="private", **at(3))
    pair.a.add(
        summary="Boring meeting",
        attendees=[{"email": "me@example.com", "self": True, "responseStatus": "declined"}],
        **at(3),
    )
    await pair.settle()
    assert [e["summary"] for e in pair.b.live()] == ["Dentist"]

    # An original that stops matching the filters loses its copy.
    pair.a.edit(keep, summary="Secret dentist")
    await pair.settle()
    assert pair.b.live() == []


async def test_include_filter_and_copies_always_sync_back() -> None:
    pair = Pair(filters=Filters(include=("family",)))
    pair.a.add(summary="Work thing", **at(2))
    family = pair.a.add(summary="Family dinner", **at(2))
    await pair.settle()
    copy = pair.copy_of(pair.b, family)
    assert [e["summary"] for e in pair.b.live()] == ["Family dinner"]

    # Renaming the copy so it no longer matches still syncs back.
    pair.b.edit(copy["id"], summary="Dinner at Nan's")
    await pair.settle()
    assert pair.a.events[family]["summary"] == "Dinner at Nan's"


async def test_lost_state_relinks_without_duplicates(pair: Pair) -> None:
    pair.a.add(summary="Dentist", **at(3))
    pair.b.add(summary="Soccer", **at(1))
    await pair.settle()
    writes = pair.api.writes

    pair.state = SyncState()
    await pair.run()

    assert pair.api.writes == writes
    assert len(pair.a.live()) == 2
    assert len(pair.b.live()) == 2
    assert pair.state.active_count == 2


async def test_recurring_series_and_occurrences(pair: Pair) -> None:
    gym = pair.a.add(
        summary="Gym",
        recurrence=["RRULE:FREQ=WEEKLY;BYDAY=TU"],
        start={"dateTime": "2026-12-01T06:00:00+10:00", "timeZone": "Australia/Brisbane"},
        end={"dateTime": "2026-12-01T07:00:00+10:00", "timeZone": "Australia/Brisbane"},
    )
    await pair.settle()
    copy = pair.copy_of(pair.b, gym)
    assert copy["recurrence"] == ["RRULE:FREQ=WEEKLY;BYDAY=TU"]

    moved = pair.a.add_occurrence(
        gym,
        "20261208T060000Z",
        summary="Gym (late)",
        start={"dateTime": "2026-12-08T18:00:00+10:00", "timeZone": "Australia/Brisbane"},
        end={"dateTime": "2026-12-08T19:00:00+10:00", "timeZone": "Australia/Brisbane"},
    )
    await pair.settle()
    copied_occurrence = pair.b.events[f"{copy['id']}_20261208T060000Z"]
    assert copied_occurrence["summary"] == "Gym (late)"

    pair.a.remove(moved)
    await pair.settle()
    assert pair.b.events[f"{copy['id']}_20261208T060000Z"]["status"] == "cancelled"

    pair.a.remove(gym)
    await pair.settle()
    assert pair.copy_of(pair.b, gym) is None


async def test_finished_series_not_backfilled(pair: Pair) -> None:
    pair.a.add(summary="Old class", recurrence=["RRULE:FREQ=WEEKLY;UNTIL=20250101"], **at(-700))
    await pair.settle()
    assert pair.b.live() == []


async def test_expired_sync_token_mirrors_deletes_missed(pair: Pair) -> None:
    dentist = pair.a.add(summary="Dentist", **at(3))
    await pair.settle()

    pair.a.remove(dentist)
    pair.a.expire_token = True
    result = await pair.run()

    assert "a" in result.full_sync
    assert pair.copy_of(pair.b, dentist) is None
    await pair.settle()


async def test_other_time_zone_formatting_is_not_a_change() -> None:
    pair = Pair(utc_b=True)
    dentist = pair.a.add(summary="Dentist", **at(3))
    await pair.settle()
    copy = pair.copy_of(pair.b, dentist)
    assert copy["start"]["dateTime"].endswith("+00:00")
    assert pair.state.active_count == 1


async def test_unsupported_event_types_are_skipped(pair: Pair) -> None:
    pair.a.add(summary="Out of office", eventType="outOfOffice", **at(2))
    await pair.settle()
    assert pair.b.live() == []


async def test_state_round_trips() -> None:
    pair = Pair()
    pair.a.add(summary="Dentist", **at(3))
    await pair.settle()
    restored = SyncState.from_dict(pair.state.to_dict())
    assert restored.to_dict() == pair.state.to_dict()
