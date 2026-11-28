"""Access tokens for the Google account(s) of a config entry."""

from __future__ import annotations

import asyncio
import time

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.config_entry_oauth2_flow import AbstractOAuth2Implementation

from .api import ApiError, GoogleAuthError


class EntryTokenProvider:
    """Refreshes one OAuth token stored under `key` in the entry's data.

    A pair can use two Google accounts, so the entry holds up to two tokens; HA's
    OAuth2Session only manages the one under "token", so refreshing is done here.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        implementation: AbstractOAuth2Implementation,
        key: str,
    ) -> None:
        self._hass = hass
        self._entry = entry
        self._implementation = implementation
        self._key = key
        self._lock = asyncio.Lock()

    async def async_get_access_token(self) -> str:
        async with self._lock:
            token = self._entry.data[self._key]
            if float(token.get("expires_at", 0)) > time.time() + 60:
                return token["access_token"]
            try:
                new_token = await self._implementation.async_refresh_token(token)
            except Exception as err:
                # Google answers 400 invalid_grant when the refresh token is revoked
                # or expired; newer HA versions raise a dedicated reauth error.
                status = getattr(err, "status", None)
                if status in (400, 401, 403) or "Reauth" in type(err).__name__:
                    raise GoogleAuthError(str(err)) from err
                raise ApiError(status or 0, f"token refresh failed: {err}") from err
            self._hass.config_entries.async_update_entry(
                self._entry, data={**self._entry.data, self._key: new_token}
            )
            return new_token["access_token"]
