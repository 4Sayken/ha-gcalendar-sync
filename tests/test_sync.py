"""Sync engine tests against in-memory calendars (no Home Assistant)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from custom_components.ha_gcalendar_sync.sync import (
    MODE_SELECTED,
    Selection,
    SideError,
    SyncEngine,
    SyncResult,
    SyncState,
)

from .fake_calendar import FakeSide

TODAY = datetime(2026, 12, 1, tzinfo=UTC)


def at(days: float, hours: float = 1) -> tuple[datetime, datetime]:
    start = TODAY + timedelta(days=days, hours=9)
    return start, start + timedelta(hours=hours)


class Pair:
    def __init__(
        self,
        *,
        two_way: bool = False,
        selection: Selection | None = None,
        **target_flags: bool,
    ) -> None:
        self.a = FakeSide("work")
        self.b = FakeSide("kids", **target_flags)
        self.state = SyncState()
        self.two_way = two_way
        self.selection = selection or Selection()
        self.today = TODAY

    async def run(self) -> SyncResult:
        engine = SyncEngine(
            self.state,
            {"a": self.a, "b": self.b},
            self.selection,
            two_way=self.two_way,
            start=self.today,
            end=self.today + timedelta(days=60),
        )
        return await engine.async_run()

    async def settle(self) -> None:
        """Run twice; the second run must change nothing."""
        await self.run()
        writes = self.a.writes + self.b.writes
        await self.run()
        assert self.a.writes + self.b.writes == writes, "a second run wrote again"

    def summaries(self, side: FakeSide) -> list[str]:
        return sorted(e.content.summary for e in side.events.values())


async def test_one_way_copies_everything_by_default() -> None:
    pair = Pair()
    pair.a.add("Soccer", *at(1), location="Oval")
    pair.a.add("Dentist", *at(3))
    pair.b.add("Bedtime story", *at(1))

    await pair.settle()

    assert pair.summaries(pair.b) == ["Bedtime story", "Dentist", "Soccer"]
    assert pair.b.find("Soccer").content.location == "Oval"
    # One-way: nothing comes back.
    assert pair.summaries(pair.a) == ["Dentist", "Soccer"]


async def test_one_way_edits_and_deletes() -> None:
    pair = Pair()
    soccer = pair.a.add("Soccer", *at(1))
    await pair.settle()

    start, end = at(2)
    pair.a.edit(soccer.key, summary="Soccer final", start=start, end=end)
    await pair.settle()
    copy = pair.b.find("Soccer final")
    assert copy.content.start == start

    pair.a.remove(soccer.key)
    await pair.settle()
    assert pair.b.events == {}


async def test_one_way_puts_back_edits_and_deletes_made_to_the_copy() -> None:
    pair = Pair()
    pair.a.add("Soccer", *at(1))
    await pair.settle()

    pair.b.edit(pair.b.find("Soccer").key, summary="Football")
    await pair.settle()
    assert pair.summaries(pair.b) == ["Soccer"]

    pair.b.remove(pair.b.find("Soccer").key)
    await pair.settle()
    assert pair.summaries(pair.b) == ["Soccer"]
    assert pair.summaries(pair.a) == ["Soccer"]


async def test_ticked_events_and_whole_series() -> None:
    pair = Pair()
    swim = pair.a.add("Swimming", *at(1))
    pair.a.add_occurrence(swim.uid, "Swimming", *at(8))
    pair.a.add("Board meeting", *at(2))
    pair.selection = Selection(mode=MODE_SELECTED, picked=frozenset({swim.uid}))

    await pair.settle()
    assert pair.summaries(pair.b) == ["Swimming", "Swimming"]

    # Unticking removes the copies.
    pair.selection = Selection(mode=MODE_SELECTED)
    await pair.settle()
    assert pair.b.events == {}


async def test_tag_word_is_used_and_stripped_one_way() -> None:
    pair = Pair(selection=Selection(mode=MODE_SELECTED, tag="#kids"))
    pair.a.add("Nan's birthday #kids", *at(4))
    pair.a.add("Haircut", *at(4), description="Bring #Kids along")
    pair.a.add("Tax deadline", *at(4))

    await pair.settle()

    assert pair.summaries(pair.b) == ["Haircut", "Nan's birthday"]
    assert pair.b.find("Haircut").content.description == "Bring along"


async def test_keyword_filters() -> None:
    pair = Pair(
        selection=Selection(mode=MODE_SELECTED, include=("school",), exclude=("cancelled",))
    )
    pair.a.add("School concert", *at(2))
    pair.a.add("School run CANCELLED", *at(2))
    pair.a.add("Gym", *at(2))
    await pair.settle()
    assert pair.summaries(pair.b) == ["School concert"]


async def test_two_way_copies_both_ways_and_mirrors_deletes() -> None:
    pair = Pair(two_way=True)
    soccer = pair.a.add("Soccer", *at(1))
    pair.b.add("Bedtime story", *at(1))
    await pair.settle()
    assert pair.summaries(pair.a) == ["Bedtime story", "Soccer"]
    assert pair.summaries(pair.b) == ["Bedtime story", "Soccer"]

    # Editing the copy changes the original.
    pair.b.edit(pair.b.find("Soccer").key, location="Oval 2")
    await pair.settle()
    assert pair.a.events[soccer.key].content.location == "Oval 2"

    # Deleting the copy deletes the original.
    pair.a.remove(pair.a.find("Bedtime story").key)
    await pair.settle()
    assert pair.summaries(pair.b) == ["Soccer"]
    assert pair.summaries(pair.a) == ["Soccer"]


async def test_two_way_conflict_from_calendar_wins() -> None:
    pair = Pair(two_way=True)
    pair.b.add("Bedtime story", *at(1))
    await pair.settle()
    pair.a.edit(pair.a.find("Bedtime story").key, summary="From work calendar")
    pair.b.edit(pair.b.find("Bedtime story").key, summary="From kids calendar")
    await pair.settle()
    assert pair.summaries(pair.a) == ["From work calendar"]
    assert pair.summaries(pair.b) == ["From work calendar"]


async def test_lost_state_doesnt_duplicate() -> None:
    pair = Pair(two_way=True)
    pair.a.add("Soccer", *at(1))
    pair.b.add("Bedtime story", *at(1))
    await pair.settle()
    writes = pair.a.writes + pair.b.writes

    pair.state = SyncState()
    await pair.settle()

    assert pair.a.writes + pair.b.writes == writes
    assert len(pair.a.events) == 2
    assert len(pair.b.events) == 2


async def test_target_without_updates_replaces_the_copy() -> None:
    pair = Pair(update=False)
    soccer = pair.a.add("Soccer", *at(1))
    await pair.settle()
    pair.a.edit(soccer.key, summary="Soccer (moved)")
    await pair.settle()
    assert pair.summaries(pair.b) == ["Soccer (moved)"]


async def test_read_only_target_reports_errors() -> None:
    pair = Pair(create=False, update=False, delete=False)
    pair.a.add("Soccer", *at(1))
    result = await pair.run()
    assert result.errors == 1
    assert pair.b.events == {}


async def test_slow_calendar_isnt_given_duplicates() -> None:
    pair = Pair()
    pair.a.add("Soccer", *at(1))
    await pair.run()
    hidden = dict(pair.b.events)
    pair.b.events.clear()  # the new copy hasn't shown up yet
    await pair.run()
    pair.b.events.update(hidden)
    await pair.settle()
    assert pair.summaries(pair.b) == ["Soccer"]


async def test_calendar_that_returns_nothing_changes_nothing() -> None:
    pair = Pair()
    pair.a.add("Soccer", *at(1))
    pair.a.add("Dentist", *at(2))
    await pair.settle()
    pair.a.broken = True
    with pytest.raises(SideError):
        await pair.run()
    assert pair.summaries(pair.b) == ["Dentist", "Soccer"]


async def test_finished_events_are_forgotten_not_deleted() -> None:
    pair = Pair()
    pair.a.add("Soccer", *at(1))
    await pair.settle()
    pair.today = TODAY + timedelta(days=5)
    await pair.settle()
    assert pair.state.links == []
    assert pair.summaries(pair.b) == ["Soccer"]


async def test_all_day_events() -> None:
    pair = Pair()
    pair.a.add("School holidays", date(2026, 12, 12), date(2026, 12, 20))
    await pair.settle()
    copy = pair.b.find("School holidays")
    assert copy.content.start == date(2026, 12, 12)


async def test_state_round_trips() -> None:
    pair = Pair()
    pair.a.add("Soccer", *at(1))
    await pair.settle()
    assert SyncState.from_dict(pair.state.to_dict()) == pair.state
