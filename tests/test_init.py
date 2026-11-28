"""Setup, entities and unload."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
import pytest

from custom_components.ha_gcalendar_sync.api import GoogleAuthError

from .conftest import make_entry


@pytest.fixture
def mock_api() -> AsyncMock:
    api = AsyncMock()
    api.async_list_events.return_value = ([], "token-1")
    with patch("custom_components.ha_gcalendar_sync.GoogleCalendarApi", return_value=api):
        yield api


@pytest.mark.usefixtures("setup_credentials")
async def test_setup_sync_and_unload(hass: HomeAssistant, mock_api: AsyncMock) -> None:
    entry = make_entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED

    # Both calendars were listed in full on the first sync.
    calls = [c.args for c in mock_api.async_list_events.await_args_list]
    assert ("me@gmail.com", None) in calls
    assert ("family@group.calendar.google.com", None) in calls

    sensor = hass.states.get("sensor.me_gmail_com_family_last_sync")
    assert sensor is not None
    assert sensor.state not in ("unknown", "unavailable")
    # No public HTTPS address in tests, so no push.
    assert sensor.attributes["push_notifications"] == "off"
    mock_api.async_watch.assert_not_awaited()

    assert hass.states.get("button.me_gmail_com_family_sync_now") is not None

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED


@pytest.mark.usefixtures("setup_credentials")
async def test_expired_sign_in_starts_reauth(hass: HomeAssistant, mock_api: AsyncMock) -> None:
    mock_api.async_list_events.side_effect = GoogleAuthError("revoked")
    entry = make_entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress()
    assert any(flow["context"]["source"] == "reauth" for flow in flows)
