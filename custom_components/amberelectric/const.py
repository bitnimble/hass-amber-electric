"""Amber Electric Constants."""

import logging

from homeassistant.const import Platform

DOMAIN = "amberelectric"
CONF_SITE_NAME = "site_name"
CONF_SITE_ID = "site_id"
CONF_PUBLISH_SLACK = "publish_slack_seconds"
CONF_FOLLOWUP_DELAY = "followup_delay_seconds"

ATTRIBUTION = "Data provided by Amber Electric"

LOGGER = logging.getLogger(__package__)
PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR]

# Defaults for cron alignment and retry timing
DEFAULT_PUBLISH_SLACK = 5
DEFAULT_FOLLOWUP_DELAY = 20
