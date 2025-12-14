"""Support for Amber Electric."""

import amberelectric

from homeassistant.const import CONF_API_TOKEN
from homeassistant.core import HomeAssistant

from .const import (
    CONF_FOLLOWUP_DELAY,
    CONF_PUBLISH_SLACK,
    CONF_SITE_ID,
    DEFAULT_FOLLOWUP_DELAY,
    DEFAULT_PUBLISH_SLACK,
    PLATFORMS,
)
from .coordinator import AmberConfigEntry, AmberUpdateCoordinator


async def async_setup_entry(hass: HomeAssistant, entry: AmberConfigEntry) -> bool:
    """Set up Amber Electric from a config entry."""
    configuration = amberelectric.Configuration(access_token=entry.data[CONF_API_TOKEN])
    api_client = amberelectric.ApiClient(configuration)
    api_instance = amberelectric.AmberApi(api_client)
    site_id = entry.data[CONF_SITE_ID]

    publish_slack = entry.options.get(CONF_PUBLISH_SLACK, DEFAULT_PUBLISH_SLACK)
    followup_delay = entry.options.get(CONF_FOLLOWUP_DELAY, DEFAULT_FOLLOWUP_DELAY)

    coordinator = AmberUpdateCoordinator(
        hass, entry, api_instance, site_id, publish_slack, followup_delay
    )
    await coordinator.async_setup()
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AmberConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
