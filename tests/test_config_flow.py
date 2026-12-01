"""Config and options flow tests."""

from __future__ import annotations

from unittest.mock import patch

from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest

from custom_components.ha_gcalendar_sync.const import (
    CONF_DAYS_AHEAD,
    CONF_EXCLUDE,
    CONF_INCLUDE,
    CONF_MODE,
    CONF_PICKED,
    CONF_SOURCE,
    CONF_TAG,
    CONF_TARGET,
    CONF_TWO_WAY,
    DOMAIN,
)

from .conftest import MockCalendar, make_entry

SETUP = "custom_components.ha_gcalendar_sync.async_setup_entry"
WHAT = {
    CONF_TAG: "#kids",
    CONF_INCLUDE: "",
    CONF_EXCLUDE: "",
    CONF_DAYS_AHEAD: 60,
}

pytestmark = pytest.mark.usefixtures("calendars")


async def _start(hass: HomeAssistant, **user_input) -> dict:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["step_id"] == "user"
    return await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_SOURCE: "calendar.work", CONF_TARGET: "calendar.kids", **user_input},
    )


async def test_one_way_with_ticked_events(hass: HomeAssistant, work: MockCalendar) -> None:
    soccer = work.add("Soccer", 1)
    work.add("Board meeting", 2)

    result = await _start(hass)
    assert result["step_id"] == "what"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_MODE: "selected", **WHAT}
    )
    assert result["step_id"] == "pick"
    labels = [o["label"] for o in result["data_schema"].schema[CONF_PICKED].config["options"]]
    assert any("Soccer" in label for label in labels)
    assert any("Board meeting" in label for label in labels)

    with patch(SETUP, return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_PICKED: [soccer.uid]}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Work → Kids"
    assert result["data"] == {CONF_SOURCE: "calendar.work", CONF_TARGET: "calendar.kids"}
    assert result["options"][CONF_PICKED] == [soccer.uid]
    assert result["options"][CONF_TWO_WAY] is False
    assert result["options"][CONF_TAG] == "#kids"


async def test_all_events_skips_the_checklist(hass: HomeAssistant) -> None:
    result = await _start(hass)
    with patch(SETUP, return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_MODE: "all", **WHAT}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_same_calendar(hass: HomeAssistant) -> None:
    result = await _start(hass, **{CONF_TARGET: "calendar.work"})
    assert result["errors"] == {"base": "same_calendar"}


async def test_two_way_needs_writable_source(hass: HomeAssistant) -> None:
    result = await _start(hass, **{CONF_TWO_WAY: True})
    assert result["errors"] == {CONF_TWO_WAY: "source_read_only"}

    # Copies can only go to a calendar Home Assistant can add events to.
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_SOURCE: "calendar.kids", CONF_TARGET: "calendar.work", CONF_TWO_WAY: False},
    )
    assert result["errors"] == {CONF_TARGET: "target_read_only"}


async def test_already_configured_either_way(hass: HomeAssistant) -> None:
    make_entry(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_SOURCE: "calendar.kids", CONF_TARGET: "calendar.work"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_options_choose_events(hass: HomeAssistant, work: MockCalendar) -> None:
    soccer = work.add("Soccer", 1)
    entry = make_entry(hass, **{CONF_MODE: "selected", CONF_PICKED: ["gone-event"]})
    with patch(SETUP, return_value=True):
        result = await hass.config_entries.options.async_init(entry.entry_id)
        assert result["type"] is FlowResultType.MENU
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": "pick"}
        )
        assert result["step_id"] == "pick"
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {CONF_PICKED: [soccer.uid]}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    # Ticks for events not in the list are kept.
    assert sorted(entry.options[CONF_PICKED]) == sorted(["gone-event", soccer.uid])


async def test_options_settings(hass: HomeAssistant) -> None:
    entry = make_entry(hass)
    with patch(SETUP, return_value=True):
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": "settings"}
        )
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {CONF_TWO_WAY: True, CONF_MODE: "all", **WHAT}
        )
        assert result["errors"] == {CONF_TWO_WAY: "source_read_only"}
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {CONF_TWO_WAY: False, CONF_MODE: "all", **WHAT, CONF_TAG: "#x"}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_TAG] == "#x"
