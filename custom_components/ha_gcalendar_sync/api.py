"""Small async client for the Google Calendar v3 API."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any, Protocol
from urllib.parse import quote

import aiohttp

API_BASE = "https://www.googleapis.com/calendar/v3"
MAX_ATTEMPTS = 4
RATE_LIMIT_REASONS = ("rateLimitExceeded", "userRateLimitExceeded", "quotaExceeded")


class GoogleCalendarError(Exception):
    """Base error for this client."""


class GoogleAuthError(GoogleCalendarError):
    """The Google sign-in has expired or been revoked."""


class ApiError(GoogleCalendarError):
    """Google returned an error, or couldn't be reached (status 0)."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(f"Google Calendar API error {status}: {message[:300]}")
        self.status = status

    @property
    def retryable(self) -> bool:
        """Whether a later attempt could succeed (network, rate limit, server)."""
        return self.status == 0 or self.status == 429 or self.status >= 500


class SyncTokenExpired(ApiError):
    """Google discarded the sync token, so a full sync is needed."""


class TokenProvider(Protocol):
    """Anything that can hand out a valid access token."""

    async def async_get_access_token(self) -> str:
        """Return a valid access token."""


class StaticTokenProvider:
    """A token that was just issued (used during setup)."""

    def __init__(self, token: dict[str, Any]) -> None:
        self._token = token

    async def async_get_access_token(self) -> str:
        return self._token["access_token"]


def _q(value: str) -> str:
    return quote(value, safe="")


class GoogleCalendarApi:
    """The handful of Calendar API calls the sync needs."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        tokens: TokenProvider,
        *,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    ) -> None:
        self._session = session
        self._tokens = tokens
        self._sleep = sleep

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        json: dict[str, Any] | None = None,
        ok_missing: bool = False,
    ) -> dict[str, Any] | None:
        url = f"{API_BASE}{path}"
        for attempt in range(MAX_ATTEMPTS):
            can_retry = attempt < MAX_ATTEMPTS - 1
            token = await self._tokens.async_get_access_token()
            try:
                async with self._session.request(
                    method,
                    url,
                    params=params,
                    json=json,
                    headers={"Authorization": f"Bearer {token}"},
                    timeout=aiohttp.ClientTimeout(total=60),
                ) as resp:
                    status = resp.status
                    if status == 204:
                        return None
                    if status < 400:
                        return await resp.json()
                    text = await resp.text()
            except (aiohttp.ClientError, TimeoutError) as err:
                if can_retry:
                    await self._sleep(2**attempt)
                    continue
                raise ApiError(0, str(err) or type(err).__name__) from err

            if ok_missing and status in (404, 410):
                return None
            if status == 401:
                raise GoogleAuthError(text)
            if status == 410:
                raise SyncTokenExpired(status, text)
            rate_limited = status == 429 or (
                status == 403 and any(reason in text for reason in RATE_LIMIT_REASONS)
            )
            if can_retry and (rate_limited or status >= 500):
                await self._sleep(2**attempt)
                continue
            raise ApiError(429 if rate_limited else status, text)
        raise ApiError(0, "request was not attempted")  # pragma: no cover

    async def async_list_calendars(self) -> list[dict[str, Any]]:
        """Return every calendar in the account's calendar list."""
        items: list[dict[str, Any]] = []
        page: str | None = None
        while True:
            params = {"maxResults": "250"}
            if page:
                params["pageToken"] = page
            data = await self._request("GET", "/users/me/calendarList", params=params) or {}
            items.extend(data.get("items", []))
            page = data.get("nextPageToken")
            if not page:
                return items

    async def async_list_events(
        self, calendar_id: str, sync_token: str | None
    ) -> tuple[list[dict[str, Any]], str | None]:
        """Return changed events since sync_token (or every event) and the next token.

        Recurring events come back as their master plus any changed or cancelled
        occurrences, which is what's needed to copy them faithfully.
        """
        items: list[dict[str, Any]] = []
        page: str | None = None
        while True:
            params = {"maxResults": "2500"}
            if sync_token:
                params["syncToken"] = sync_token
            if page:
                params["pageToken"] = page
            data = (
                await self._request("GET", f"/calendars/{_q(calendar_id)}/events", params=params)
                or {}
            )
            items.extend(data.get("items", []))
            page = data.get("nextPageToken")
            if not page:
                return items, data.get("nextSyncToken")

    async def async_insert_event(self, calendar_id: str, body: dict[str, Any]) -> dict[str, Any]:
        return (
            await self._request(
                "POST",
                f"/calendars/{_q(calendar_id)}/events",
                params={"sendUpdates": "none"},
                json=body,
            )
            or {}
        )

    async def async_patch_event(
        self, calendar_id: str, event_id: str, body: dict[str, Any]
    ) -> dict[str, Any]:
        return (
            await self._request(
                "PATCH",
                f"/calendars/{_q(calendar_id)}/events/{_q(event_id)}",
                params={"sendUpdates": "none"},
                json=body,
            )
            or {}
        )

    async def async_delete_event(self, calendar_id: str, event_id: str) -> None:
        """Delete an event (or one occurrence); already-gone events are fine."""
        await self._request(
            "DELETE",
            f"/calendars/{_q(calendar_id)}/events/{_q(event_id)}",
            params={"sendUpdates": "none"},
            ok_missing=True,
        )

    async def async_watch(
        self, calendar_id: str, channel_id: str, address: str, token: str, ttl: int
    ) -> dict[str, Any]:
        """Ask Google to POST to address whenever the calendar's events change."""
        return (
            await self._request(
                "POST",
                f"/calendars/{_q(calendar_id)}/events/watch",
                json={
                    "id": channel_id,
                    "type": "web_hook",
                    "address": address,
                    "token": token,
                    "params": {"ttl": str(ttl)},
                },
            )
            or {}
        )

    async def async_stop_channel(self, channel_id: str, resource_id: str) -> None:
        await self._request(
            "POST",
            "/channels/stop",
            json={"id": channel_id, "resourceId": resource_id},
            ok_missing=True,
        )
