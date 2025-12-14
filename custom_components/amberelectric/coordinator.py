"""Amber Electric Coordinator."""

from __future__ import annotations

from typing import Any

import amberelectric
from amberelectric.models.actual_interval import ActualInterval
from amberelectric.models.channel import ChannelType
from amberelectric.models.current_interval import CurrentInterval
from amberelectric.models.forecast_interval import ForecastInterval
from amberelectric.models.price_descriptor import PriceDescriptor
from amberelectric.rest import ApiException

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import async_call_later, async_track_utc_time_change
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import LOGGER

type AmberConfigEntry = ConfigEntry[AmberUpdateCoordinator]


def is_current(interval: ActualInterval | CurrentInterval | ForecastInterval) -> bool:
    """Return true if the supplied interval is a CurrentInterval."""
    return isinstance(interval, CurrentInterval)


def is_forecast(interval: ActualInterval | CurrentInterval | ForecastInterval) -> bool:
    """Return true if the supplied interval is a ForecastInterval."""
    return isinstance(interval, ForecastInterval)


def is_general(interval: ActualInterval | CurrentInterval | ForecastInterval) -> bool:
    """Return true if the supplied interval is on the general channel."""
    return interval.channel_type == ChannelType.GENERAL


def is_controlled_load(
    interval: ActualInterval | CurrentInterval | ForecastInterval,
) -> bool:
    """Return true if the supplied interval is on the controlled load channel."""
    return interval.channel_type == ChannelType.CONTROLLEDLOAD


def is_feed_in(interval: ActualInterval | CurrentInterval | ForecastInterval) -> bool:
    """Return true if the supplied interval is on the feed in channel."""
    return interval.channel_type == ChannelType.FEEDIN


def normalize_descriptor(descriptor: PriceDescriptor | None) -> str | None:
    """Return the snake case versions of descriptor names. Returns None if the name is not recognized."""
    if descriptor is None:
        return None
    if descriptor.value == "spike":
        return "spike"
    if descriptor.value == "high":
        return "high"
    if descriptor.value == "neutral":
        return "neutral"
    if descriptor.value == "low":
        return "low"
    if descriptor.value == "veryLow":
        return "very_low"
    if descriptor.value == "extremelyLow":
        return "extremely_low"
    if descriptor.value == "negative":
        return "negative"
    return None


class AmberUpdateCoordinator(DataUpdateCoordinator):
    """AmberUpdateCoordinator - In charge of downloading the data for a site, which all the sensors read."""

    config_entry: AmberConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: AmberConfigEntry,
        api: amberelectric.AmberApi,
        site_id: str,
        publish_slack_seconds: int,
        followup_delay: int,
    ) -> None:
        """Initialise the data service."""
        super().__init__(
            hass,
            LOGGER,
            config_entry=config_entry,
            name="amberelectric",
            # We schedule aligned refreshes ourselves instead of using timedelta polling.
            update_interval=None,
        )
        self._api = api
        self.site_id = site_id
        self._aligned_poll_cancel: CALLBACK_TYPE | None = None
        self._followup_cancel: CALLBACK_TYPE | None = None
        # Run slightly after the 5-minute boundary to allow Amber's publishes to land.
        self._publish_slack_seconds = publish_slack_seconds
        # Safety follow-up to catch slightly late publishes.
        self._followup_delay = followup_delay

    async def async_setup(self) -> None:
        """Start cron-aligned polling with a small slack window."""

        if self._aligned_poll_cancel is not None:
            return

        self._aligned_poll_cancel = async_track_utc_time_change(
            self.hass,
            self._handle_time_tick,
            minute=list(range(0, 60, 5)),
            second=self._publish_slack_seconds,
        )
        self.config_entry.async_on_unload(self._aligned_poll_cancel)

    def update_price_data(self) -> dict[str, dict[str, Any]]:
        """Update callback."""

        LOGGER.debug("Fetching Amber prices for site %s", self.site_id)
        result: dict[str, dict[str, Any]] = {
            "current": {},
            "descriptors": {},
            "forecasts": {},
            "grid": {},
        }
        try:
            data = self._api.get_current_prices(self.site_id, next=300)
            intervals = [interval.actual_instance for interval in data]
        except ApiException as api_exception:
            raise UpdateFailed("Missing price data, skipping update") from api_exception

        current = [interval for interval in intervals if is_current(interval)]
        forecasts = [interval for interval in intervals if is_forecast(interval)]
        general = [interval for interval in current if is_general(interval)]

        if len(general) == 0:
            raise UpdateFailed("No general channel configured")

        result["current"]["general"] = general[0]
        result["descriptors"]["general"] = normalize_descriptor(general[0].descriptor)
        result["forecasts"]["general"] = [
            interval for interval in forecasts if is_general(interval)
        ]
        result["grid"]["renewables"] = round(general[0].renewables)
        result["grid"]["price_spike"] = general[0].spike_status.value
        tariff_information = general[0].tariff_information
        if tariff_information:
            result["grid"]["demand_window"] = tariff_information.demand_window

        controlled_load = [
            interval for interval in current if is_controlled_load(interval)
        ]
        if controlled_load:
            result["current"]["controlled_load"] = controlled_load[0]
            result["descriptors"]["controlled_load"] = normalize_descriptor(
                controlled_load[0].descriptor
            )
            result["forecasts"]["controlled_load"] = [
                interval for interval in forecasts if is_controlled_load(interval)
            ]

        feed_in = [interval for interval in current if is_feed_in(interval)]
        if feed_in:
            result["current"]["feed_in"] = feed_in[0]
            result["descriptors"]["feed_in"] = normalize_descriptor(
                feed_in[0].descriptor
            )
            result["forecasts"]["feed_in"] = [
                interval for interval in forecasts if is_feed_in(interval)
            ]

        first_interval = intervals[0] if intervals else None
        LOGGER.debug("Fetched new Amber data first interval: %s", first_interval)
        return result

    async def _async_update_data(self) -> dict[str, Any]:
        """Async update wrapper."""
        return await self.hass.async_add_executor_job(self.update_price_data)

    @callback
    async def _handle_time_tick(self, now) -> None:
        """Run on each aligned tick and queue a follow-up refresh."""

        LOGGER.debug("Aligned tick at %s: requesting refresh", now)
        previous_start = self._current_general_start()
        await self.async_request_refresh()

        if not self.last_update_success:
            LOGGER.debug("Last refresh failed; scheduling follow-up")
            self._schedule_followup()
            return

        current_start = self._current_general_start()
        if current_start is None or previous_start is None:
            LOGGER.debug(
                "Missing start time context (prev=%s current=%s); scheduling follow-up",
                previous_start,
                current_start,
            )
            self._schedule_followup()
            return

        if current_start == previous_start:
            LOGGER.debug(
                "Start time unchanged (%s); scheduling follow-up", current_start
            )
            self._schedule_followup()
        else:
            LOGGER.debug(
                "Start time advanced (prev=%s current=%s); cancelling follow-up",
                previous_start,
                current_start,
            )
            self._cancel_followup()

    @callback
    def _schedule_followup(self) -> None:
        """Schedule a single follow-up refresh after the slack window."""

        if self._followup_cancel:
            LOGGER.debug("Cancelling pending follow-up refresh")
            self._followup_cancel()
            self._followup_cancel = None

        async def _run_followup(now) -> None:
            LOGGER.debug("Running follow-up refresh at %s", now)
            self._followup_cancel = None
            await self.async_request_refresh()

        LOGGER.debug(
            "Scheduling follow-up refresh in %ss after aligned tick", self._followup_delay
        )
        self._followup_cancel = async_call_later(
            self.hass, self._followup_delay, _run_followup
        )
        self.config_entry.async_on_unload(self._followup_cancel)

    @callback
    def _cancel_followup(self) -> None:
        """Cancel any pending follow-up refresh."""

        if self._followup_cancel:
            LOGGER.debug("Cancelling pending follow-up refresh")
            self._followup_cancel()
            self._followup_cancel = None

    def _current_general_start(self):
        """Return the start time of the current general interval, if available."""

        try:
            interval = self.data["current"]["general"]
        except (KeyError, TypeError):
            return None

        return getattr(interval, "start_time", None)
