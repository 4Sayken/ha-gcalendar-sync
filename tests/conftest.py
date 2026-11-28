"""Fixtures for HA Gcalendar Sync tests."""

from __future__ import annotations

from collections.abc import Generator
import time
from typing import Any
from unittest.mock import AsyncMock, patch

from homeassistant.components.application_credentials import (
    ClientCredential,
    async_import_client_credential,
)
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ha_gcalendar_sync.const import (
    CONF_CALENDAR_A,
    CONF_CALENDAR_A_NAME,
    CONF_CALENDAR_B,
    CONF_CALENDAR_B_NAME,
    CONF_SAME_ACCOUNT,
    CONF_TOKEN,
    CONF_WEBHOOK_ID,
    DOMAIN,
)

CLIENT_ID = "1234.apps.googleusercontent.com"
CLIENT_SECRET = "secret"

CALENDARS: list[dict[str, Any]] = [
    {"id": "me@gmail.com", "summary": "me@gmail.com", "primary": True, "accessRole": "owner"},
    {"id": "family@group.calendar.google.com", "summary": "Family", "accessRole": "writer"},
    {"id": "holidays@group.v.calendar.google.com", "summary": "Holidays", "accessRole": "reader"},
]


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load integrations from custom_components."""


@pytest.fixture
async def setup_credentials(hass: HomeAssistant) -> None:
    assert await async_setup_component(hass, "application_credentials", {})
    # Set up before the test HTTP client freezes the router.
    assert await async_setup_component(hass, "webhook", {})
    await async_import_client_credential(
        hass, DOMAIN, ClientCredential(CLIENT_ID, CLIENT_SECRET), "cred"
    )


@pytest.fixture
def mock_flow_api() -> Generator[AsyncMock]:
    api = AsyncMock()
    api.async_list_calendars.return_value = CALENDARS
    with patch(
        "custom_components.ha_gcalendar_sync.config_flow.GoogleCalendarApi", return_value=api
    ):
        yield api


def make_entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="me@gmail.com ↔ Family",
        unique_id="family@group.calendar.google.com|me@gmail.com",
        data={
            "auth_implementation": "cred",
            CONF_TOKEN: {
                "access_token": "access",
                "refresh_token": "refresh",
                "expires_at": time.time() + 3600,
                "expires_in": 3600,
                "token_type": "Bearer",
            },
            CONF_SAME_ACCOUNT: True,
            CONF_CALENDAR_A: "me@gmail.com",
            CONF_CALENDAR_B: "family@group.calendar.google.com",
            CONF_CALENDAR_A_NAME: "me@gmail.com",
            CONF_CALENDAR_B_NAME: "Family",
            CONF_WEBHOOK_ID: "abc123",
        },
        options={},
    )
    entry.add_to_hass(hass)
    return entry
