"""Constants for HA Gcalendar Sync."""

from __future__ import annotations

DOMAIN = "ha_gcalendar_sync"

# Config entry data
CONF_SOURCE = "source"
CONF_TARGET = "target"

# Options
CONF_TWO_WAY = "two_way"
CONF_MODE = "mode"
CONF_PICKED = "picked"
CONF_TAG = "tag"
CONF_INCLUDE = "include_keywords"
CONF_EXCLUDE = "exclude_keywords"
CONF_DAYS_AHEAD = "days_ahead"
CONF_POLL_MINUTES = "poll_minutes"

DEFAULT_TAG = "#sync"
DEFAULT_DAYS_AHEAD = 60
DEFAULT_POLL_MINUTES = 5
MAX_PICK_OPTIONS = 300

STORAGE_VERSION = 1
REFRESH_COOLDOWN = 5  # seconds to gather calendar changes before syncing
