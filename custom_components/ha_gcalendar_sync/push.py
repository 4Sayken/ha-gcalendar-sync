"""Google push notifications: a webhook plus a watch channel per calendar."""

from __future__ import annotations

import hmac
import logging
import secrets
import time
from typing import TYPE_CHECKING
import uuid

from aiohttp import web
from homeassistant.components import webhook
from homeassistant.const import METH_POST
from homeassistant.core import HomeAssistant
from homeassistant.helpers.network import NoURLAvailableError

from .api import GoogleCalendarApi, GoogleCalendarError
from .const import CHANNEL_RENEW_BEFORE, CHANNEL_TTL, DOMAIN
from .sync import SIDES

if TYPE_CHECKING:
    from .coordinator import GCalSyncCoordinator

_LOGGER = logging.getLogger(__name__)


class PushManager:
    """Keeps Google's watch channels pointing at this entry's webhook.

    Google only delivers to a public HTTPS address. With Nabu Casa that's a
    cloudhook; otherwise it's the external URL set in Settings > Network. With
    neither, the pair falls back to polling.
    """

    def __init__(
        self, hass: HomeAssistant, coordinator: GCalSyncCoordinator, webhook_id: str
    ) -> None:
        self._hass = hass
        self._coordinator = coordinator
        self._webhook_id = webhook_id
        self._url: str | None = None
        self._registered = False
        self._warned = False

    @property
    def active(self) -> bool:
        channels = self._coordinator.state.channels
        return self._url is not None and all(side in channels for side in SIDES)

    async def async_start(self) -> None:
        webhook.async_register(
            self._hass,
            DOMAIN,
            "HA Gcalendar Sync",
            self._webhook_id,
            self._async_handle,
            allowed_methods=[METH_POST],
        )
        self._registered = True
        self._url = await self._async_get_url()
        if self._url is None:
            _LOGGER.info(
                "%s: no public HTTPS address for Google to notify, so changes are found by polling",
                self._coordinator.name,
            )
            await self._async_stop_channels()
            return
        await self.async_renew()

    async def async_stop(self) -> None:
        if self._registered:
            webhook.async_unregister(self._hass, self._webhook_id)
            self._registered = False
        await self._async_stop_channels()

    async def _async_get_url(self) -> str | None:
        if "cloud" in self._hass.config.components:
            from homeassistant.components import cloud

            if cloud.async_active_subscription(self._hass):
                try:
                    return await cloud.async_get_or_create_cloudhook(self._hass, self._webhook_id)
                except Exception as err:  # cloud raises several unrelated types
                    _LOGGER.debug("Couldn't create a Nabu Casa cloudhook: %s", err)
        try:
            url = webhook.async_generate_url(
                self._hass, self._webhook_id, allow_internal=False, prefer_external=True
            )
        except NoURLAvailableError:
            return None
        return url if url.startswith("https://") else None

    async def async_renew(self) -> None:
        """Create channels that are missing, expiring soon, or point elsewhere."""
        if self._url is None:
            return
        state = self._coordinator.state
        now = time.time()
        changed = False
        for side in SIDES:
            channel = state.channels.get(side)
            if (
                channel
                and channel.get("address") == self._url
                and channel.get("expiration", 0) > now + CHANNEL_RENEW_BEFORE
            ):
                continue
            if channel:
                await self._async_stop_channel(side)
            api: GoogleCalendarApi = self._coordinator.apis[side]  # type: ignore[assignment]
            channel_id = uuid.uuid4().hex
            token = secrets.token_urlsafe(32)
            try:
                resp = await api.async_watch(
                    self._coordinator.calendars[side], channel_id, self._url, token, CHANNEL_TTL
                )
            except GoogleCalendarError as err:
                if not self._warned:
                    _LOGGER.warning(
                        "Google wouldn't send push notifications to %s, so %s will poll "
                        "instead: %s",
                        self._url,
                        self._coordinator.name,
                        err,
                    )
                    self._warned = True
                continue
            state.channels[side] = {
                "id": channel_id,
                "resource_id": resp.get("resourceId", ""),
                "token": token,
                "address": self._url,
                "expiration": int(resp.get("expiration", 0)) / 1000 or now + CHANNEL_TTL,
            }
            changed = True
        if changed:
            await self._coordinator.async_save()
        self._coordinator.set_poll_interval(self.active)

    async def _async_stop_channel(self, side: str) -> None:
        channel = self._coordinator.state.channels.pop(side, None)
        if not channel:
            return
        try:
            await self._coordinator.apis[side].async_stop_channel(  # type: ignore[attr-defined]
                channel["id"], channel["resource_id"]
            )
        except GoogleCalendarError as err:
            _LOGGER.debug("Couldn't stop watch channel %s: %s", channel["id"], err)

    async def _async_stop_channels(self) -> None:
        if not self._coordinator.state.channels:
            return
        for side in SIDES:
            await self._async_stop_channel(side)
        await self._coordinator.async_save()

    async def _async_handle(
        self, hass: HomeAssistant, webhook_id: str, request: web.Request
    ) -> web.Response:
        channel_id = request.headers.get("X-Goog-Channel-ID", "")
        token = request.headers.get("X-Goog-Channel-Token", "")
        for channel in self._coordinator.state.channels.values():
            if channel["id"] == channel_id and hmac.compare_digest(channel["token"], token):
                break
        else:
            return web.Response(status=200)
        if request.headers.get("X-Goog-Resource-State") != "sync":
            await self._coordinator.async_request_refresh()
        return web.Response(status=200)
