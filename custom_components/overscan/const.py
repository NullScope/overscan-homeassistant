"""Constants for the Overscan integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "overscan"

CONF_API_KEY: Final = "api_key"
CONF_CODE: Final = "code"
# Option: the binary sensor whose state is reported as Art Mode.
CONF_ART_MODE_ENTITY: Final = "art_mode_entity"

DEFAULT_DEVICE_NAME: Final = "Home Assistant"

# The menu itself polls every two seconds; status is cheap to answer.
SCAN_INTERVAL: Final = timedelta(seconds=10)

# The states the TV service reports in /v1/status.
SYNC_STATES: Final = [
    "setup",
    "off",
    "standby",
    "waiting",
    "connecting",
    "streaming",
    "restoring",
    "retrying",
    "stopped",
    "error",
]
