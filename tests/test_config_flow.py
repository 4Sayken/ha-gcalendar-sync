"""Config and options flow tests."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import config_entry_oauth2_flow
import pytest
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from custom_components.ha_gcalendar_sync.const import (
    CONF_CALENDAR_A,
    CONF_CALENDAR_B,
    CONF_EXCLUDE,
    CONF_INCLUDE,
    CONF_SAME_ACCOUNT,
    CONF_SKIP_DECLINED,
    CONF_SKIP_PRIVATE,
    CONF_TOKEN_B,
    DOMAIN,
    OAUTH2_AUTHORIZE,
    OAUTH2_TOKEN,
)

from .conftest import CLIENT_ID, make_entry

REDIRECT = "https://example.com/auth/external/callback"
FILTERS = {
    CONF_INCLUDE: "",
    CONF_EXCLUDE: "work",
    CONF_SKIP_PRIVATE: True,
    CONF_SKIP_DECLINED: True,
}


async def _sign_in(hass: HomeAssistant, client, flow_id: str, url: str) -> dict:
    state = config_entry_oauth2_flow._encode_jwt(
        hass, {"flow_id": flow_id, "redirect_uri": REDIRECT}
    )
    assert url.startswith(OAUTH2_AUTHORIZE)
    assert f"client_id={CLIENT_ID}" in url
    assert "access_type=offline" in url
    resp = await client.get(f"/auth/external/callback?code=abcd&state={state}")
    assert resp.status == 200
    return await hass.config_entries.flow.async_configure(flow_id)


@pytest.fixture
def token_endpoint(aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.post(
        OAUTH2_TOKEN,
        json={
            "refresh_token": "refresh",
            "access_token": "access",
            "token_type": "Bearer",
            "expires_in": 3600,
        },
    )


@pytest.mark.usefixtures("current_request_with_host", "setup_credentials", "token_endpoint")
async def test_same_account_flow(
    hass: HomeAssistant, hass_client_no_auth: ClientSessionGenerator, mock_flow_api: AsyncMock
) -> None:
    client = await hass_client_no_auth()
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.EXTERNAL_STEP

    result = await _sign_in(hass, client, result["flow_id"], result["url"])
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "second_account"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "same_account"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "calendars"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_CALENDAR_A: "me@gmail.com", CONF_CALENDAR_B: "me@gmail.com"}
    )
    assert result["errors"] == {"base": "same_calendar"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_CALENDAR_A: "me@gmail.com", CONF_CALENDAR_B: "family@group.calendar.google.com"},
    )
    assert result["step_id"] == "filters"

    with patch("custom_components.ha_gcalendar_sync.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], FILTERS)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "me@gmail.com ↔ Family"
    data = result["data"]
    assert data[CONF_SAME_ACCOUNT] is True
    assert CONF_TOKEN_B not in data
    assert data["token"]["refresh_token"] == "refresh"
    assert result["options"] == FILTERS
    assert result["result"].unique_id == "family@group.calendar.google.com|me@gmail.com"


@pytest.mark.usefixtures("current_request_with_host", "setup_credentials", "token_endpoint")
async def test_other_account_flow(
    hass: HomeAssistant, hass_client_no_auth: ClientSessionGenerator, mock_flow_api: AsyncMock
) -> None:
    client = await hass_client_no_auth()
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await _sign_in(hass, client, result["flow_id"], result["url"])
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "other_account"}
    )
    assert result["type"] is FlowResultType.EXTERNAL_STEP

    result = await _sign_in(hass, client, result["flow_id"], result["url"])
    assert result["step_id"] == "calendars"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_CALENDAR_A: "me@gmail.com", CONF_CALENDAR_B: "family@group.calendar.google.com"},
    )
    with patch("custom_components.ha_gcalendar_sync.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], FILTERS)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_SAME_ACCOUNT] is False
    assert result["data"][CONF_TOKEN_B]["access_token"] == "access"


@pytest.mark.usefixtures("current_request_with_host", "setup_credentials", "token_endpoint")
async def test_already_configured(
    hass: HomeAssistant, hass_client_no_auth: ClientSessionGenerator, mock_flow_api: AsyncMock
) -> None:
    make_entry(hass)
    client = await hass_client_no_auth()
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await _sign_in(hass, client, result["flow_id"], result["url"])
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "same_account"}
    )
    # The same pair the other way round is still the same pair.
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_CALENDAR_A: "family@group.calendar.google.com", CONF_CALENDAR_B: "me@gmail.com"},
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


@pytest.mark.usefixtures("current_request_with_host", "setup_credentials", "token_endpoint")
async def test_no_writable_calendars(
    hass: HomeAssistant, hass_client_no_auth: ClientSessionGenerator, mock_flow_api: AsyncMock
) -> None:
    mock_flow_api.async_list_calendars.return_value = [
        {"id": "holidays", "summary": "Holidays", "accessRole": "reader"}
    ]
    client = await hass_client_no_auth()
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await _sign_in(hass, client, result["flow_id"], result["url"])
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_calendars"


async def test_options_flow(hass: HomeAssistant) -> None:
    entry = make_entry(hass)
    with patch("custom_components.ha_gcalendar_sync.async_setup_entry", return_value=True):
        result = await hass.config_entries.options.async_init(entry.entry_id)
        assert result["step_id"] == "init"
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {**FILTERS, CONF_INCLUDE: "family"}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_INCLUDE] == "family"
