"""Setup, syncing through real calendar entities, and unload."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ha_gcalendar_sync.const import CONF_MODE, CONF_PICKED, CONF_TAG, DOMAIN

from .conftest import MockCalendar, make_entry

pytestmark = pytest.mark.usefixtures("calendars")


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_copies_selected_events(
    hass: HomeAssistant, work: MockCalendar, kids: MockCalendar
) -> None:
    soccer = work.add("Soccer", 1, location="Oval")
    work.add("Nan's birthday #kids", 3)
    work.add("Board meeting", 2)
    entry = make_entry(
        hass, **{CONF_MODE: "selected", CONF_PICKED: [soccer.uid], CONF_TAG: "#kids"}
    )

    await _setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert kids.summaries() == ["Nan's birthday", "Soccer"]

    sensor = hass.states.get("sensor.work_kids_last_sync")
    assert sensor is not None
    assert sensor.state not in ("unknown", "unavailable")
    assert sensor.attributes["direction"] == "one-way"

    # Editing the original updates the copy on the next sync.
    work.events[0] = work.events[0].__class__(
        summary="Soccer final",
        start=soccer.start,
        end=soccer.end,
        location="Oval",
        uid=soccer.uid,
    )
    await hass.services.async_call(
        "button", "press", {"entity_id": "button.work_kids_sync_now"}, blocking=True
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert kids.summaries() == ["Nan's birthday", "Soccer final"]

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_old_oauth_entries_must_be_re_added(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, version=1, data={}, title="old")
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.MIGRATION_ERROR
