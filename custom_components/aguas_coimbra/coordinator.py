"""Coordinator: polls the portal and keeps the Energy statistics in sync."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import logging
import math
from typing import Any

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
from homeassistant.const import CURRENCY_EURO, UnitOfVolume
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
    MeterStatus,
    Reading,
    find_meter,
    meter_keys,
    meter_status,
    parse_readings,
    raw_meter,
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
from .tariff import BASE_DAYS, BillingCycleCost, Tariff

_LOGGER = logging.getLogger(__name__)

type AguasCoimbraConfigEntry = ConfigEntry[AguasCoimbraCoordinator]

HOUR = timedelta(hours=1)
CYCLE = timedelta(days=BASE_DAYS)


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
    meter: MeterStatus = field(default_factory=MeterStatus)
    cycle_start: datetime | None = None
    cycle_days: int | None = None
    cycle_liters: float | None = None
    cycle_cost: dict[str, float] | None = None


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
        self.tariff = Tariff.from_options(dict(entry.options))
        self.subscription_id: str = entry.data[CONF_SUBSCRIPTION_ID]
        self._set_meter_number(entry.data[CONF_METER_NUMBER])
        self.meter_key = MeterKey(number=self.meter_number)
        self.meters_raw: list[dict] = []
        self.meter_status = MeterStatus()
        self.last_raw_sample: dict | None = None
        self.last_query: dict | None = None
        self._cost_checked = False

    def _set_meter_number(self, number: str) -> None:
        self.meter_number = number
        slug = slugify(number)
        self.statistic_id = f"{DOMAIN}:{slug}_water_consumption"
        self.cost_statistic_id = f"{DOMAIN}:{slug}_water_cost"

    # ---------------------------------------------------------------- meter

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
            return
        available = meter_keys(self.meters_raw)
        if len(available) == 1:
            # The configured number isn't the portal's meter number (often the
            # client/installation number was entered). The contract has one
            # meter, so it must be that one: adopt it permanently.
            _LOGGER.warning(
                "Meter %s not found on contract %s; using its only meter %s",
                self.meter_number,
                self.subscription_id,
                available[0].number,
            )
            self._adopt_meter(available[0])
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
        self._set_meter_number(meter.number)
        self.hass.config_entries.async_update_entry(
            entry,
            data={**entry.data, CONF_METER_NUMBER: meter.number},
            title=f"Águas de Coimbra {meter.number}",
            unique_id=meter.number.lower(),
        )

    async def _refresh_meter_status(self) -> None:
        """Register reading and billing dates change daily; cheap to re-read."""
        try:
            self.meters_raw = await self.api.get_meters(self.subscription_id)
        except AguasCoimbraAuthError:
            raise
        except AguasCoimbraError as err:
            _LOGGER.debug("Meter status not refreshed: %s", err)
            return
        if row := raw_meter(self.meters_raw, self.meter_number):
            self.meter_status = meter_status(row)

    # --------------------------------------------------------------- update

    async def _async_update_data(self) -> AguasCoimbraData:
        now = dt_util.now()
        last_stat = await self._last_statistic(self.statistic_id)
        last_cost = await self._last_statistic(self.cost_statistic_id)
        if last_stat is not None and (
            last_cost is None
            or last_cost["start"] < last_stat["start"]
            or await self._cost_history_incomplete(now)
        ):
            # Cost history missing, behind, or starting later than the volume
            # history (added in an upgrade): rebuild both from the full window.
            _LOGGER.info("Rebuilding cost history for %s", self.cost_statistic_id)
            last_stat = None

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
            await self._refresh_meter_status()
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

        hourly: dict[datetime, float] = defaultdict(float)
        for reading in readings:
            hourly[floor_hour(reading.timestamp)] += reading.liters

        await self._import_statistics(hourly, resync_from)
        return self._summarise(readings, hourly, now)

    # -------------------------------------------------------- billing cycle

    def _cycle_anchor(self) -> datetime | None:
        """Local midnight of the last billed reading (when bands reset)."""
        if (billed := self.meter_status.last_billed_reading) is None:
            return None
        return dt_util.start_of_local_day(dt_util.as_local(billed))

    def cycle_start(self, ts: datetime) -> datetime:
        """Start of the billing cycle containing ts.

        The portal only tells us the latest bill date; earlier cycles are
        assumed to be 30 days long, which is what the bands are sized for.
        """
        anchor = self._cycle_anchor()
        if anchor is None:
            return dt_util.start_of_local_day(dt_util.as_local(ts)).replace(day=1)
        if ts >= anchor:
            return anchor
        steps = math.ceil((anchor - ts) / CYCLE)
        return anchor - steps * CYCLE

    # ---------------------------------------------------------------- stats

    async def _last_statistic(self, statistic_id: str) -> Any:
        result = await get_instance(self.hass).async_add_executor_job(
            get_last_statistics, self.hass, 1, statistic_id, True, {"sum"}
        )
        rows = result.get(statistic_id)
        return rows[0] if rows else None

    async def _first_start(self, statistic_id: str, since: datetime) -> float | None:
        result = await get_instance(self.hass).async_add_executor_job(
            statistics_during_period,
            self.hass,
            since,
            None,
            {statistic_id},
            "day",
            None,
            {"sum"},
        )
        rows = result.get(statistic_id) or []
        return rows[0]["start"] if rows else None

    async def _cost_history_incomplete(self, now: datetime) -> bool:
        if self._cost_checked:
            return False
        self._cost_checked = True
        since = now - timedelta(days=INITIAL_HISTORY_DAYS + 1)
        volume_first = await self._first_start(self.statistic_id, since)
        cost_first = await self._first_start(self.cost_statistic_id, since)
        if volume_first is None:
            return False
        return cost_first is None or cost_first > volume_first + 86400

    async def _sum_before(self, statistic_id: str, start: datetime) -> float:
        """Running total of the last imported hour before `start` (0 if none)."""
        result = await get_instance(self.hass).async_add_executor_job(
            statistics_during_period,
            self.hass,
            start - timedelta(days=14),
            start,
            {statistic_id},
            "hour",
            None,
            {"sum"},
        )
        rows = result.get(statistic_id) or []
        return float(rows[-1].get("sum") or 0.0) if rows else 0.0

    async def _import_statistics(
        self, hourly: dict[datetime, float], resync_from: datetime
    ) -> None:
        new_hours = [h for h in hourly if h >= resync_from]
        if not new_hours:
            _LOGGER.debug("No new readings to import")
            return

        # Only rewrite from the first hour the portal actually returned, so an
        # incomplete answer can't blank out hours imported earlier.
        first, last = min(new_hours), max(new_hours)
        volume_sum = await self._sum_before(self.statistic_id, first)
        cost_sum = await self._sum_before(self.cost_statistic_id, first)

        # Seed the band position with what was used earlier in the same cycle.
        cycle = BillingCycleCost(self.tariff)
        current_cycle = self.cycle_start(first)
        cycle.used_m3 = (
            sum(v for h, v in hourly.items() if current_cycle <= h < first) / 1000
        )

        volume_stats: list[StatisticData] = []
        cost_stats: list[StatisticData] = []
        hour = first
        while hour <= last:
            if (start := self.cycle_start(hour)) != current_cycle:
                current_cycle = start
                cycle.reset()
            liters = hourly.get(hour, 0.0)
            cost = cycle.hour(liters)
            volume_sum += liters
            cost_sum += cost
            volume_stats.append(StatisticData(start=hour, state=liters, sum=volume_sum))
            cost_stats.append(
                StatisticData(start=hour, state=round(cost, 4), sum=round(cost_sum, 4))
            )
            hour += HOUR

        async_add_external_statistics(
            self.hass,
            StatisticMetaData(
                mean_type=StatisticMeanType.NONE,
                has_sum=True,
                name=f"Águas de Coimbra {self.meter_number} consumption",
                source=DOMAIN,
                statistic_id=self.statistic_id,
                unit_class=VolumeConverter.UNIT_CLASS,
                unit_of_measurement=UnitOfVolume.LITERS,
            ),
            volume_stats,
        )
        async_add_external_statistics(
            self.hass,
            StatisticMetaData(
                mean_type=StatisticMeanType.NONE,
                has_sum=True,
                name=f"Águas de Coimbra {self.meter_number} cost",
                source=DOMAIN,
                statistic_id=self.cost_statistic_id,
                unit_class=None,
                unit_of_measurement=CURRENCY_EURO,
            ),
            cost_stats,
        )
        _LOGGER.debug(
            "Imported %d hourly statistics (%s → %s) for %s",
            len(volume_stats),
            first,
            last,
            self.statistic_id,
        )

    # -------------------------------------------------------------- sensors

    def _summarise(
        self,
        readings: list[Reading],
        hourly: dict[datetime, float],
        now: datetime,
    ) -> AguasCoimbraData:
        today = dt_util.start_of_local_day(now)
        yesterday = today - timedelta(days=1)
        week_start = today - timedelta(days=7)
        month_start = today.replace(day=1)

        def total(start: datetime, end: datetime) -> float | None:
            subset = [r.liters for r in readings if start <= r.timestamp < end]
            return round(sum(subset), 2) if subset else None

        cycle_start = cycle_days = cycle_liters = cycle_cost = None
        if (anchor := self._cycle_anchor()) is not None:
            cycle_start = anchor
            cycle_days = max(1, (today - anchor).days)  # invoice counts nights
            cycle_liters = round(sum(v for h, v in hourly.items() if h >= anchor), 1)
            cycle_cost = self.tariff.bill(cycle_liters / 1000, cycle_days)

        latest = readings[-1] if readings else None
        return AguasCoimbraData(
            last_reading_time=latest.timestamp if latest else None,
            last_reading_liters=latest.liters if latest else None,
            yesterday=total(yesterday, today),
            last_7_days=total(week_start, today),
            this_month=total(month_start, now + timedelta(days=1)),
            readings_in_window=len(readings),
            meter=self.meter_status,
            cycle_start=cycle_start,
            cycle_days=cycle_days,
            cycle_liters=cycle_liters,
            cycle_cost=cycle_cost,
        )
