"""Config flow: pick two calendars, then choose which events to sync."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.calendar import CalendarEntityFeature
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)
from homeassistant.util import dt as dt_util
import voluptuous as vol

from .calendars import HaCalendarSide, calendar_features, calendar_name
from .const import (
    CONF_DAYS_AHEAD,
    CONF_EXCLUDE,
    CONF_INCLUDE,
    CONF_MODE,
    CONF_PICKED,
    CONF_POLL_MINUTES,
    CONF_SOURCE,
    CONF_TAG,
    CONF_TARGET,
    CONF_TWO_WAY,
    DEFAULT_DAYS_AHEAD,
    DEFAULT_POLL_MINUTES,
    DEFAULT_TAG,
    DOMAIN,
    MAX_PICK_OPTIONS,
)
from .coordinator import sync_window
from .sync import MODE_ALL, MODE_SELECTED, Ev, SideError

CREATE = CalendarEntityFeature.CREATE_EVENT


def _when(event: Ev) -> str:
    start = event.content.start
    if isinstance(start, datetime):
        local = dt_util.as_local(start)
        hour = local.hour % 12 or 12
        suffix = "am" if local.hour < 12 else "pm"
        return f"{local:%a} {local.day} {local:%b}, {hour}:{local:%M} {suffix}"
    return f"{start:%a} {start.day} {start:%b} (all day)"


async def async_pick_options(
    hass: HomeAssistant, source: str, options: dict[str, Any]
) -> list[SelectOptionDict]:
    """Upcoming events in the source calendar, one entry per repeating series."""
    start, end = sync_window(options)
    try:
        events = await HaCalendarSide(hass, source).async_list(start, end)
    except SideError:
        return []
    series: dict[str, list[Ev]] = {}
    for event in sorted(events, key=lambda e: (str(e.content.start), e.content.summary)):
        series.setdefault(event.series, []).append(event)
    choices = []
    for key, occurrences in list(series.items())[:MAX_PICK_OPTIONS]:
        first = occurrences[0]
        label = f"{_when(first)} · {first.content.summary or '(no title)'}"
        if len(occurrences) > 1:
            label += f" · repeats ({len(occurrences)} upcoming)"
        choices.append(SelectOptionDict(value=key, label=label))
    return choices


def _pick_schema(choices: list[SelectOptionDict]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Optional(CONF_PICKED, default=[]): SelectSelector(
                SelectSelectorConfig(options=choices, multiple=True, mode=SelectSelectorMode.LIST)
            )
        }
    )


def _what_schema() -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_MODE, default=MODE_SELECTED): SelectSelector(
                SelectSelectorConfig(
                    options=[MODE_ALL, MODE_SELECTED],
                    translation_key=CONF_MODE,
                    mode=SelectSelectorMode.LIST,
                )
            ),
            vol.Optional(CONF_TAG, default=DEFAULT_TAG): TextSelector(),
            vol.Optional(CONF_INCLUDE, default=""): TextSelector(),
            vol.Optional(CONF_EXCLUDE, default=""): TextSelector(),
            vol.Optional(CONF_DAYS_AHEAD, default=DEFAULT_DAYS_AHEAD): NumberSelector(
                NumberSelectorConfig(
                    min=1, max=365, step=1, mode=NumberSelectorMode.BOX, unit_of_measurement="days"
                )
            ),
        }
    )


def _two_way_error(hass: HomeAssistant, source: str, two_way: bool) -> str | None:
    if two_way and not calendar_features(hass, source) & CREATE:
        return "source_read_only"
    return None


class GCalSyncConfigFlow(ConfigFlow, domain=DOMAIN):
    """Choose the calendars, the direction, and the events to sync."""

    VERSION = 2

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._options: dict[str, Any] = {}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return GCalSyncOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            source, target = user_input[CONF_SOURCE], user_input[CONF_TARGET]
            two_way = user_input.get(CONF_TWO_WAY, False)
            if source == target:
                errors["base"] = "same_calendar"
            elif not calendar_features(self.hass, target) & CREATE:
                errors[CONF_TARGET] = "target_read_only"
            elif error := _two_way_error(self.hass, source, two_way):
                errors[CONF_TWO_WAY] = error
            else:
                # Either direction counts as the same pair: two pairs between the
                # same calendars would copy each other's copies forever.
                await self.async_set_unique_id("|".join(sorted((source, target))))
                self._abort_if_unique_id_configured()
                self._data = {CONF_SOURCE: source, CONF_TARGET: target}
                self._options = {CONF_TWO_WAY: two_way}
                return await self.async_step_what()

        schema = vol.Schema(
            {
                vol.Required(CONF_SOURCE): EntitySelector(EntitySelectorConfig(domain="calendar")),
                vol.Required(CONF_TARGET): EntitySelector(
                    EntitySelectorConfig(
                        filter=[
                            {
                                "domain": "calendar",
                                "supported_features": [
                                    "calendar.CalendarEntityFeature.CREATE_EVENT"
                                ],
                            }
                        ]
                    )
                ),
                vol.Optional(CONF_TWO_WAY, default=False): BooleanSelector(),
            }
        )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(schema, user_input or {}),
            errors=errors,
        )

    async def async_step_what(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is None:
            return self.async_show_form(step_id="what", data_schema=_what_schema())
        self._options.update(user_input)
        if user_input[CONF_MODE] == MODE_SELECTED:
            return await self.async_step_pick()
        return self._create()

    async def async_step_pick(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            self._options[CONF_PICKED] = user_input.get(CONF_PICKED, [])
            return self._create()
        choices = await async_pick_options(self.hass, self._data[CONF_SOURCE], self._options)
        if not choices:
            self._options[CONF_PICKED] = []
            return self._create()
        return self.async_show_form(step_id="pick", data_schema=_pick_schema(choices))

    def _create(self) -> ConfigFlowResult:
        arrow = "↔" if self._options.get(CONF_TWO_WAY) else "→"
        title = (
            f"{calendar_name(self.hass, self._data[CONF_SOURCE])} {arrow} "
            f"{calendar_name(self.hass, self._data[CONF_TARGET])}"
        )
        return self.async_create_entry(title=title, data=self._data, options=self._options)


class GCalSyncOptionsFlow(OptionsFlow):
    """Tick events, or change the settings."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="init", menu_options=["pick", "settings"])

    async def async_step_pick(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        options = dict(self.config_entry.options)
        choices = await async_pick_options(self.hass, self.config_entry.data[CONF_SOURCE], options)
        shown = {choice["value"] for choice in choices}
        if user_input is not None:
            # Keep ticks for events that aren't in the list right now.
            kept = [key for key in options.get(CONF_PICKED, []) if key not in shown]
            options[CONF_PICKED] = kept + list(user_input.get(CONF_PICKED, []))
            return self.async_create_entry(data=options)
        if not choices:
            return self.async_abort(reason="no_events")
        picked = [key for key in options.get(CONF_PICKED, []) if key in shown]
        return self.async_show_form(
            step_id="pick",
            data_schema=self.add_suggested_values_to_schema(
                _pick_schema(choices), {CONF_PICKED: picked}
            ),
        )

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            source = self.config_entry.data[CONF_SOURCE]
            if error := _two_way_error(self.hass, source, user_input.get(CONF_TWO_WAY, False)):
                errors[CONF_TWO_WAY] = error
            else:
                return self.async_create_entry(data={**self.config_entry.options, **user_input})
        schema = vol.Schema(
            {
                vol.Optional(CONF_TWO_WAY, default=False): BooleanSelector(),
                **_what_schema().schema,
                vol.Optional(CONF_POLL_MINUTES, default=DEFAULT_POLL_MINUTES): NumberSelector(
                    NumberSelectorConfig(
                        min=1,
                        max=60,
                        step=1,
                        mode=NumberSelectorMode.BOX,
                        unit_of_measurement="min",
                    )
                ),
            }
        )
        return self.async_show_form(
            step_id="settings",
            data_schema=self.add_suggested_values_to_schema(
                schema, user_input or dict(self.config_entry.options)
            ),
            errors=errors,
        )
