"""Constants for HA Gcalendar Sync."""

from __future__ import annotations

DOMAIN = "ha_gcalendar_sync"

OAUTH2_AUTHORIZE = "https://accounts.google.com/o/oauth2/v2/auth"
OAUTH2_TOKEN = "https://oauth2.googleapis.com/token"
SCOPES = ["https://www.googleapis.com/auth/calendar"]

# Config entry data. Side "a" is the "from" calendar, side "b" the "to" calendar.
CONF_TOKEN = "token"
CONF_TOKEN_B = "token_b"
CONF_SAME_ACCOUNT = "same_account"
CONF_CALENDAR_A = "calendar_a"
CONF_CALENDAR_B = "calendar_b"
CONF_CALENDAR_A_NAME = "calendar_a_name"
CONF_CALENDAR_B_NAME = "calendar_b_name"
CONF_WEBHOOK_ID = "webhook_id"

# Options
CONF_INCLUDE = "include_keywords"
CONF_EXCLUDE = "exclude_keywords"
CONF_SKIP_PRIVATE = "skip_private"
CONF_SKIP_DECLINED = "skip_declined"
CONF_POLL_MINUTES = "poll_minutes"

DEFAULT_SKIP_PRIVATE = False
DEFAULT_SKIP_DECLINED = True
POLL_MINUTES_WITH_PUSH = 15
POLL_MINUTES_WITHOUT_PUSH = 5

# Private extended properties written on every copy, so copies can be recognised
# (and relinked) even if the saved link table is lost.
MARKER_PAIR = "hagcs_pair"
MARKER_ORIGIN_CAL = "hagcs_origin_cal"
MARKER_ORIGIN_ID = "hagcs_origin_id"

STORAGE_VERSION = 1
REFRESH_COOLDOWN = 3  # seconds to gather push notifications before syncing

CHANNEL_TTL = 7 * 24 * 3600  # Google's maximum for calendar watch channels
CHANNEL_RENEW_BEFORE = 24 * 3600
