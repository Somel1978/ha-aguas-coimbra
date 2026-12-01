"""Coordinator: polls the portal and keeps the Energy statistics in sync."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
import logging

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    get_last_statistics,
    statistics_during_period,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util, slugify
from homeassistant.util.unit_conversion import VolumeConverter

from .api import (
    AguasCoimbraApi,
    AguasCoimbraAuthError,
    AguasCoimbraError,
    MeterKey,
    Reading,
    find_meter,
    meter_keys,
    parse_readings,
)
from .const import (
    CONF_METER_NUMBER,
    CONF_SUBSCRIPTION_ID,
    DOMAIN,
    INITIAL_HISTORY_DAYS,
    RESYNC_WINDOW,
    SENSOR_HISTORY_DAYS,
    UPDATE_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)

type AguasCoimbraConfigEntry = ConfigEntry[AguasCoimbraCoordinator]

HOUR = timedelta(hours=1)


def floor_hour(ts: datetime) -> datetime:
    """Start of the UTC hour containing ts."""
    return dt_util.as_utc(ts).replace(minute=0, second=0, microsecond=0)


@dataclass(slots=True)
class AguasCoimbraData:
    """What the sensors read."""

    last_reading_time: datetime | None
    last_reading_liters: float | None
    yesterday: float | None
    last_7_days: float | None
    this_month: float | None
    readings_in_window: int


class AguasCoimbraCoordinator(DataUpdateCoordinator[AguasCoimbraData]):
    """Fetches readings and imports them as hourly statistics."""

    config_entry: AguasCoimbraConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: AguasCoimbraConfigEntry,
        api: AguasCoimbraApi,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
        )
        self.api = api
        self.meter_number: str = entry.data[CONF_METER_NUMBER]
        self.subscription_id: str = entry.data[CONF_SUBSCRIPTION_ID]
        self.statistic_id = f"{DOMAIN}:{slugify(self.meter_number)}_water_consumption"
        self.last_raw_sample: dict | None = None
        self.meter_key = MeterKey(number=self.meter_number)
        self.meters_raw: list[dict] = []
        self.last_query: dict | None = None

    async def _async_setup(self) -> None:
        """Resolve the meter's brand/product codes from the contract."""
        try:
            self.meters_raw = await self.api.get_meters(self.subscription_id)
        except AguasCoimbraAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except AguasCoimbraError as err:
            _LOGGER.warning("Could not list meters, using default codes: %s", err)
            return
        if found := find_meter(self.meters_raw, self.meter_number):
            self.meter_key = found
            _LOGGER.debug("Meter resolved: %s", found)
            return
        available = meter_keys(self.meters_raw)
        if len(available) == 1:
            # The configured number isn't the portal's meter number (often the
            # client/installation number was entered). The contract has one
            # meter, so it must be that one: adopt it permanently.
            found = available[0]
            _LOGGER.warning(
                "Meter %s not found on contract %s; using its only meter %s",
                self.meter_number,
                self.subscription_id,
                found.number,
            )
            self._adopt_meter(found)
            return
        _LOGGER.warning(
            "Meter %s not found on contract %s (meters there: %s); using default codes",
            self.meter_number,
            self.subscription_id,
            ", ".join(m.number for m in available) or "none",
        )

    def _adopt_meter(self, meter: MeterKey) -> None:
        entry = self.config_entry
        self.meter_key = meter
        self.meter_number = meter.number
        self.statistic_id = f"{DOMAIN}:{slugify(meter.number)}_water_consumption"
        self.hass.config_entries.async_update_entry(
            entry,
            data={**entry.data, CONF_METER_NUMBER: meter.number},
            title=f"Águas de Coimbra {meter.number}",
            unique_id=meter.number.lower(),
        )

    async def _async_update_data(self) -> AguasCoimbraData:
        now = dt_util.now()
        last_stat = await self._last_statistic()

        if last_stat is None:
            resync_from = floor_hour(
                dt_util.start_of_local_day(now - timedelta(days=INITIAL_HISTORY_DAYS))
            )
        else:
            resync_from = floor_hour(
                dt_util.utc_from_timestamp(last_stat["start"]) - RESYNC_WINDOW
            )

        sensor_from = dt_util.start_of_local_day(
            now - timedelta(days=SENSOR_HISTORY_DAYS)
        )
        fetch_from = min(dt_util.as_local(resync_from), sensor_from).date()

        try:
            self.last_query = {
                "meter": self.meter_key.number,
                "brand": self.meter_key.brand,
                "product": self.meter_key.product,
                "subscription": self.subscription_id,
                "from": fetch_from.isoformat(),
                "to": now.date().isoformat(),
            }
            raw = await self.api.get_consumption(
                self.meter_key, self.subscription_id, fetch_from, now.date()
            )
        except AguasCoimbraAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except AguasCoimbraError as err:
            raise UpdateFailed(str(err)) from err

        self.last_query["returned"] = len(raw)
        if raw:
            self.last_raw_sample = raw[-1]
        readings = parse_readings(raw, dt_util.get_default_time_zone())
        _LOGGER.debug(
            "Fetched %d readings for meter %s since %s",
            len(readings),
            self.meter_number,
            fetch_from,
        )

        await self._import_statistics(readings, resync_from)
        return self._summarise(readings, now)

    # ---------------------------------------------------------------- stats

    async def _last_statistic(self):
        result = await get_instance(self.hass).async_add_executor_job(
            get_last_statistics, self.hass, 1, self.statistic_id, True, {"sum"}
        )
        rows = result.get(self.statistic_id)
        return rows[0] if rows else None

    async def _sum_before(self, start: datetime) -> float:
        """Running total of the last imported hour before `start` (0 if none)."""
        result = await get_instance(self.hass).async_add_executor_job(
            statistics_during_period,
            self.hass,
            start - timedelta(days=14),
            start,
            {self.statistic_id},
            "hour",
            None,
            {"sum"},
        )
        rows = result.get(self.statistic_id) or []
        return float(rows[-1].get("sum") or 0.0) if rows else 0.0

    async def _import_statistics(
        self, readings: list[Reading], resync_from: datetime
    ) -> None:
        hourly: dict[datetime, float] = defaultdict(float)
        for reading in readings:
            hour = floor_hour(reading.timestamp)
            if hour >= resync_from:
                hourly[hour] += reading.liters
        if not hourly:
            _LOGGER.debug("No new readings to import")
            return

        # Only rewrite from the first hour the portal actually returned, so an
        # incomplete answer can't blank out hours imported earlier.
        first, last = min(hourly), max(hourly)
        running = await self._sum_before(first)

        stats: list[StatisticData] = []
        hour = first
        while hour <= last:
            liters = hourly.get(hour, 0.0)
            running += liters
            stats.append(StatisticData(start=hour, state=liters, sum=running))
            hour += HOUR

        metadata = StatisticMetaData(
            mean_type=StatisticMeanType.NONE,
            has_sum=True,
            name=f"Águas de Coimbra {self.meter_number} consumption",
            source=DOMAIN,
            statistic_id=self.statistic_id,
            unit_class=VolumeConverter.UNIT_CLASS,
            unit_of_measurement=UnitOfVolume.LITERS,
        )
        async_add_external_statistics(self.hass, metadata, stats)
        _LOGGER.debug(
            "Imported %d hourly statistics (%s → %s) for %s",
            len(stats),
            first,
            last,
            self.statistic_id,
        )

    # -------------------------------------------------------------- sensors

    def _summarise(self, readings: list[Reading], now: datetime) -> AguasCoimbraData:
        today = dt_util.start_of_local_day(now)
        yesterday = today - timedelta(days=1)
        week_start = today - timedelta(days=7)
        month_start = today.replace(day=1)

        def total(start: datetime, end: datetime) -> float | None:
            subset = [r.liters for r in readings if start <= r.timestamp < end]
            return round(sum(subset), 2) if subset else None

        latest = readings[-1] if readings else None
        return AguasCoimbraData(
            last_reading_time=latest.timestamp if latest else None,
            last_reading_liters=latest.liters if latest else None,
            yesterday=total(yesterday, today),
            last_7_days=total(week_start, today),
            this_month=total(month_start, now + timedelta(days=1)),
            readings_in_window=len(readings),
        )
