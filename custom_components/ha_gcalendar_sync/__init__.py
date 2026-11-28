"""HA Gcalendar Sync: two-way mirroring between two Google calendars."""

from __future__ import annotations

import contextlib

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_entry_oauth2_flow
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import ApiError, GoogleAuthError, GoogleCalendarApi
from .auth import EntryTokenProvider
from .const import CONF_SAME_ACCOUNT, CONF_TOKEN, CONF_TOKEN_B, CONF_WEBHOOK_ID, DOMAIN
from .coordinator import GCalSyncConfigEntry, GCalSyncCoordinator, store_for
from .push import PushManager
from .sync import Filters

PLATFORMS: list[Platform] = [Platform.BUTTON, Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: GCalSyncConfigEntry) -> bool:
    """Set up one sync pair."""
    try:
        implementation = await config_entry_oauth2_flow.async_get_config_entry_implementation(
            hass, entry
        )
    except ValueError as err:
        raise ConfigEntryNotReady("The Google application credentials are missing") from err

    token_a = EntryTokenProvider(hass, entry, implementation, CONF_TOKEN)
    token_b = (
        token_a
        if entry.data.get(CONF_SAME_ACCOUNT)
        else EntryTokenProvider(hass, entry, implementation, CONF_TOKEN_B)
    )
    for provider in dict.fromkeys((token_a, token_b)):
        try:
            await provider.async_get_access_token()
        except GoogleAuthError as err:
            raise ConfigEntryAuthFailed("Google sign-in has expired") from err
        except ApiError as err:
            raise ConfigEntryNotReady(f"Couldn't reach Google: {err}") from err

    session = async_get_clientsession(hass)
    coordinator = GCalSyncCoordinator(
        hass,
        entry,
        {"a": GoogleCalendarApi(session, token_a), "b": GoogleCalendarApi(session, token_b)},
    )
    await coordinator.async_load()
    entry.runtime_data = coordinator

    push = PushManager(hass, coordinator, entry.data[CONF_WEBHOOK_ID])
    coordinator.push = push
    await push.async_start()
    coordinator.set_poll_interval(push.active)

    entry.async_on_unload(entry.add_update_listener(_async_entry_updated))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # The first sync copies existing events and can take a while, so it runs in
    # the background rather than holding up startup.
    entry.async_create_background_task(
        hass, coordinator.async_refresh(), f"{DOMAIN} sync {entry.title}"
    )
    return True


async def _async_entry_updated(hass: HomeAssistant, entry: GCalSyncConfigEntry) -> None:
    # Token refreshes also update the entry; only option changes need a reload.
    coordinator = entry.runtime_data
    if dict(entry.options) == coordinator.options_snapshot:
        return
    if Filters.from_options(dict(entry.options)) != Filters.from_options(
        coordinator.options_snapshot
    ):
        # Re-check every event against the new filters.
        coordinator.state.tokens = {}
        await coordinator.async_save()
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: GCalSyncConfigEntry) -> bool:
    coordinator = entry.runtime_data
    if coordinator.push is not None:
        await coordinator.push.async_stop()
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    await coordinator.async_save()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Forget the saved links. Events already copied stay in both calendars."""
    await store_for(hass, entry.entry_id).async_remove()
    if "cloud" in hass.config.components:
        from homeassistant.components import cloud

        with contextlib.suppress(Exception):
            await cloud.async_delete_cloudhook(hass, entry.data[CONF_WEBHOOK_ID])
