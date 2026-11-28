"""Config flow: sign in, pick the two calendars, set filters."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components import webhook
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntry, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import config_entry_oauth2_flow
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)
import voluptuous as vol

from .api import GoogleCalendarApi, GoogleCalendarError, StaticTokenProvider
from .const import (
    CONF_CALENDAR_A,
    CONF_CALENDAR_A_NAME,
    CONF_CALENDAR_B,
    CONF_CALENDAR_B_NAME,
    CONF_EXCLUDE,
    CONF_INCLUDE,
    CONF_POLL_MINUTES,
    CONF_SAME_ACCOUNT,
    CONF_SKIP_DECLINED,
    CONF_SKIP_PRIVATE,
    CONF_TOKEN,
    CONF_TOKEN_B,
    CONF_WEBHOOK_ID,
    DEFAULT_SKIP_DECLINED,
    DEFAULT_SKIP_PRIVATE,
    DOMAIN,
    SCOPES,
)

WRITABLE = ("owner", "writer")


def _calendar_name(calendar: dict[str, Any]) -> str:
    return calendar.get("summaryOverride") or calendar.get("summary") or calendar["id"]


def _filter_schema(with_poll: bool) -> vol.Schema:
    fields: dict[Any, Any] = {
        vol.Optional(CONF_INCLUDE, default=""): TextSelector(),
        vol.Optional(CONF_EXCLUDE, default=""): TextSelector(),
        vol.Optional(CONF_SKIP_PRIVATE, default=DEFAULT_SKIP_PRIVATE): BooleanSelector(),
        vol.Optional(CONF_SKIP_DECLINED, default=DEFAULT_SKIP_DECLINED): BooleanSelector(),
    }
    if with_poll:
        fields[vol.Optional(CONF_POLL_MINUTES)] = NumberSelector(
            NumberSelectorConfig(
                min=1, max=60, step=1, mode=NumberSelectorMode.BOX, unit_of_measurement="min"
            )
        )
    return vol.Schema(fields)


class OAuth2FlowHandler(config_entry_oauth2_flow.AbstractOAuth2FlowHandler, domain=DOMAIN):
    """Sign in to one or two Google accounts and choose a pair of calendars."""

    DOMAIN = DOMAIN
    VERSION = 1

    def __init__(self) -> None:
        super().__init__()
        self._side = "a"
        self._same_account = False
        self._implementation: str | None = None
        self._tokens: dict[str, dict[str, Any]] = {}
        self._calendars: dict[str, list[dict[str, Any]]] = {}
        self._data: dict[str, Any] = {}

    @property
    def logger(self) -> logging.Logger:
        return logging.getLogger(__name__)

    @property
    def extra_authorize_data(self) -> dict[str, Any]:
        # offline + consent makes Google always return a refresh token.
        return {"scope": " ".join(SCOPES), "access_type": "offline", "prompt": "consent"}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return GCalSyncOptionsFlow()

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is None:
            return self.async_show_form(step_id="reauth_confirm")
        return await self.async_step_user()

    async def async_oauth_create_entry(self, data: dict[str, Any]) -> ConfigFlowResult:
        """Called after each Google sign-in."""
        side = self._side
        token = data[CONF_TOKEN]
        self._implementation = data["auth_implementation"]
        api = GoogleCalendarApi(async_get_clientsession(self.hass), StaticTokenProvider(token))
        try:
            calendars = await api.async_list_calendars()
        except GoogleCalendarError:
            return self.async_abort(reason="cannot_connect")
        writable = [cal for cal in calendars if cal.get("accessRole") in WRITABLE]
        if not writable:
            return self.async_abort(reason="no_calendars")
        self._tokens[side] = token
        self._calendars[side] = writable
        if side == "a":
            return await self.async_step_second_account()
        return await self._async_accounts_done()

    async def async_step_second_account(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self.async_show_menu(
            step_id="second_account", menu_options=["same_account", "other_account"]
        )

    async def async_step_same_account(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        self._same_account = True
        self._calendars["b"] = self._calendars["a"]
        return await self._async_accounts_done()

    async def async_step_other_account(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        self._side = "b"
        return await self.async_step_auth()

    async def _async_accounts_done(self) -> ConfigFlowResult:
        if self.source != SOURCE_REAUTH:
            return await self.async_step_calendars()
        entry = self._get_reauth_entry()
        ids = {side: {cal["id"] for cal in self._calendars[side]} for side in ("a", "b")}
        if (
            entry.data[CONF_CALENDAR_A] not in ids["a"]
            or entry.data[CONF_CALENDAR_B] not in ids["b"]
        ):
            return self.async_abort(reason="wrong_account")
        data = {**entry.data, CONF_TOKEN: self._tokens["a"], CONF_SAME_ACCOUNT: self._same_account}
        data.pop(CONF_TOKEN_B, None)
        if not self._same_account:
            data[CONF_TOKEN_B] = self._tokens["b"]
        return self.async_update_reload_and_abort(entry, data=data)

    def _options(self, side: str) -> list[SelectOptionDict]:
        calendars = self._calendars[side]
        email = next((cal["id"] for cal in calendars if cal.get("primary")), None)
        options = []
        for cal in sorted(calendars, key=lambda c: (not c.get("primary"), _calendar_name(c))):
            name = _calendar_name(cal)
            label = (
                name if self._same_account or not email or name == email else f"{name} ({email})"
            )
            options.append(SelectOptionDict(value=cal["id"], label=label))
        return options

    async def async_step_calendars(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            cal_a, cal_b = user_input[CONF_CALENDAR_A], user_input[CONF_CALENDAR_B]
            if cal_a == cal_b:
                errors["base"] = "same_calendar"
            else:
                await self.async_set_unique_id("|".join(sorted((cal_a, cal_b))))
                self._abort_if_unique_id_configured()
                names = {
                    side: {cal["id"]: _calendar_name(cal) for cal in self._calendars[side]}
                    for side in ("a", "b")
                }
                self._data = {
                    CONF_CALENDAR_A: cal_a,
                    CONF_CALENDAR_B: cal_b,
                    CONF_CALENDAR_A_NAME: names["a"][cal_a],
                    CONF_CALENDAR_B_NAME: names["b"][cal_b],
                }
                return await self.async_step_filters()

        def dropdown(side: str) -> SelectSelector:
            return SelectSelector(
                SelectSelectorConfig(options=self._options(side), mode=SelectSelectorMode.DROPDOWN)
            )

        return self.async_show_form(
            step_id="calendars",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_CALENDAR_A): dropdown("a"),
                    vol.Required(CONF_CALENDAR_B): dropdown("b"),
                }
            ),
            errors=errors,
        )

    async def async_step_filters(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is None:
            return self.async_show_form(step_id="filters", data_schema=_filter_schema(False))
        data = {
            "auth_implementation": self._implementation,
            CONF_TOKEN: self._tokens["a"],
            CONF_SAME_ACCOUNT: self._same_account,
            CONF_WEBHOOK_ID: webhook.async_generate_id(),
            **self._data,
        }
        if not self._same_account:
            data[CONF_TOKEN_B] = self._tokens["b"]
        title = f"{self._data[CONF_CALENDAR_A_NAME]} ↔ {self._data[CONF_CALENDAR_B_NAME]}"
        return self.async_create_entry(title=title, data=data, options=user_input)


class GCalSyncOptionsFlow(OptionsFlow):
    """Change filters and the fallback polling interval."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                _filter_schema(True), self.config_entry.options
            ),
        )
