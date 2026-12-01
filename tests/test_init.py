"""Setup, sensors and statistics import."""

from datetime import datetime, timedelta

from freezegun.api import FrozenDateTimeFactory

from homeassistant.components.recorder import Recorder
from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.aguas_coimbra.const import ENDPOINT_CONSUMPTION, ENDPOINT_LOGIN

from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from .conftest import mock_consumption, mock_login

STAT_ID = "aguas_coimbra:ab12345_water_consumption"


def reading(ts: datetime, liters: float) -> dict:
    return {"date": ts.isoformat(), "consumption": liters, "cil": "PT000"}


async def _hourly(hass, start, end):
    from homeassistant.components.recorder import get_instance

    result = await get_instance(hass).async_add_executor_job(
        statistics_during_period, hass, start, end, {STAT_ID}, "hour", None, {"state", "sum"}
    )
    return result.get(STAT_ID, [])


async def test_setup_sensors_and_statistics(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    aioclient_mock,
    entry,
    freezer: FrozenDateTimeFactory,
):
    await hass.config.async_set_time_zone("Europe/Lisbon")
    freezer.move_to("2026-12-01T20:00:00+00:00")
    t0 = datetime.fromisoformat("2026-11-30T10:00:00+00:00")
    data = [
        reading(t0, 10),
        reading(t0 + timedelta(minutes=15), 5),       # same hour as t0
        reading(t0 + timedelta(hours=3), 20),         # gap of 2 empty hours
        reading(datetime.fromisoformat("2026-12-01T08:00:00+00:00"), 7),
    ]
    mock_login(aioclient_mock)
    mock_consumption(aioclient_mock, data)

    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED

    yesterday = hass.states.get("sensor.aguas_de_coimbra_ab12345_yesterday")
    assert float(yesterday.state) == 35
    month = hass.states.get("sensor.aguas_de_coimbra_ab12345_this_month")
    assert float(month.state) == 7
    last = hass.states.get("sensor.aguas_de_coimbra_ab12345_last_reading")
    assert float(last.state) == 7
    ts = hass.states.get("sensor.aguas_de_coimbra_ab12345_last_reading_time")
    assert ts.state == "2026-12-01T08:00:00+00:00"
    assert ts.attributes["energy_statistic_id"] == STAT_ID

    await async_wait_recording_done(hass)
    rows = await _hourly(hass, t0 - timedelta(hours=1), t0 + timedelta(days=2))
    by_start = {dt_util.utc_from_timestamp(r["start"]): (r["state"], r["sum"]) for r in rows}
    assert by_start[t0] == (15, 15)
    assert by_start[t0 + timedelta(hours=1)] == (0, 15)  # gap filled with zero
    assert by_start[t0 + timedelta(hours=3)] == (20, 35)
    last_hour = datetime.fromisoformat("2026-12-01T08:00:00+00:00")
    assert by_start[last_hour] == (7, 42)
    assert max(by_start) == last_hour

    # Portal later publishes a late reading inside an already imported hour
    # plus a new one: the late hour is rewritten and sums stay continuous.
    aioclient_mock.clear_requests()
    mock_login(aioclient_mock)
    mock_consumption(
        aioclient_mock,
        data
        + [
            reading(t0 + timedelta(hours=3, minutes=30), 4),
            reading(datetime.fromisoformat("2026-12-01T09:00:00+00:00"), 1),
        ],
    )
    freezer.tick(timedelta(minutes=31))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)

    rows = await _hourly(hass, t0 - timedelta(hours=1), t0 + timedelta(days=2))
    by_start = {dt_util.utc_from_timestamp(r["start"]): (r["state"], r["sum"]) for r in rows}
    assert by_start[t0] == (15, 15)
    assert by_start[t0 + timedelta(hours=3)] == (24, 39)
    assert by_start[last_hour] == (7, 46)
    assert by_start[last_hour + timedelta(hours=1)] == (1, 47)


async def test_partial_answer_does_not_blank_history(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    aioclient_mock,
    entry,
    freezer: FrozenDateTimeFactory,
):
    freezer.move_to("2026-12-01T20:00:00+00:00")
    t0 = datetime.fromisoformat("2026-11-30T10:00:00+00:00")
    mock_login(aioclient_mock)
    mock_consumption(aioclient_mock, [reading(t0, 10), reading(t0 + timedelta(hours=5), 10)])
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)

    # Second answer only contains the newest hour.
    aioclient_mock.clear_requests()
    mock_login(aioclient_mock)
    mock_consumption(aioclient_mock, [reading(t0 + timedelta(hours=6), 3)])
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)

    rows = await _hourly(hass, t0 - timedelta(hours=1), t0 + timedelta(days=1))
    by_start = {dt_util.utc_from_timestamp(r["start"]): (r["state"], r["sum"]) for r in rows}
    assert by_start[t0] == (10, 10)
    assert by_start[t0 + timedelta(hours=5)] == (10, 20)
    assert by_start[t0 + timedelta(hours=6)] == (3, 23)


async def test_auth_failure_starts_reauth(
    recorder_mock: Recorder, hass: HomeAssistant, aioclient_mock, entry
):
    aioclient_mock.post(ENDPOINT_LOGIN, status=401)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert any(f["context"]["source"] == "reauth" for f in flows)


async def test_portal_down_retries(
    recorder_mock: Recorder, hass: HomeAssistant, aioclient_mock, entry
):
    mock_login(aioclient_mock)
    aioclient_mock.get(ENDPOINT_CONSUMPTION, status=500)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_unload(recorder_mock: Recorder, hass: HomeAssistant, aioclient_mock, entry):
    mock_login(aioclient_mock)
    mock_consumption(aioclient_mock, [])
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED
