"""Billing-cycle sensors, register reading and cost statistics."""

from datetime import datetime, timedelta

from freezegun.api import FrozenDateTimeFactory
import pytest

from homeassistant.components.recorder import Recorder, get_instance
from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.aguas_coimbra.tariff import Tariff
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from .conftest import mock_consumption, mock_login

METER_ROW = {
    "chaveContador": {"codigoMarca": "AF", "numeroContador": "AB12345", "codigoProduto": "AG"},
    "funcoesContador": [
        {
            "ultimaLeitura": 378.0,
            "dataUltimaLeitura": "2026-11-17T00:00:00.000+00:00",
            "dataInicioComunicacao": "2026-12-07T00:00:00.000+00:00",
            "dataFimComunicacao": "2026-12-14T00:00:00.000+00:00",
        }
    ],
    "ultimaLeitura": {
        "leituras": [
            {"dataLeitura": "2026-11-30T00:00:00.000+00:00", "leitura": 378.0, "origem": "Telecontagem"},
            {"dataLeitura": "2026-12-01T00:00:00.000+00:00", "leitura": 379.0, "origem": "Telecontagem"},
        ]
    },
}
COST_ID = "aguas_coimbra:ab12345_water_cost"


def r(ts: str, liters: float) -> dict:
    return {"date": ts, "consumption": liters}


async def test_billing_sensors_and_cost_stats(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    aioclient_mock,
    entry,
    freezer: FrozenDateTimeFactory,
):
    await hass.config.async_set_time_zone("Europe/Lisbon")
    freezer.move_to("2026-12-01T20:00:00+00:00")
    readings = [
        r("2026-11-16T10:00:00+00:00", 1000),  # previous cycle
        r("2026-11-17T10:00:00+00:00", 2500),  # current cycle
        r("2026-11-20T10:00:00+00:00", 3000),  # crosses band 1 limit
    ]
    mock_login(aioclient_mock)
    mock_consumption(aioclient_mock, readings, meters=[METER_ROW])
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    meter = hass.states.get("sensor.aguas_de_coimbra_ab12345_meter_reading")
    assert float(meter.state) == 379
    assert meter.attributes["last_billed_reading_m3"] == 378

    period = hass.states.get("sensor.aguas_de_coimbra_ab12345_billing_period_consumption")
    assert float(period.state) == 5500
    assert period.attributes["days"] == 14

    cost = hass.states.get("sensor.aguas_de_coimbra_ab12345_billing_period_cost")
    assert float(cost.state) == Tariff().bill(5.5, 14)["total"]
    assert cost.attributes["estimate"] is True

    await async_wait_recording_done(hass)
    rows = await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        dt_util.parse_datetime("2026-11-16T00:00:00+00:00"),
        dt_util.parse_datetime("2026-11-21T00:00:00+00:00"),
        {COST_ID},
        "hour",
        None,
        {"state", "sum"},
    )
    by = {dt_util.utc_from_timestamp(x["start"]): x for x in rows[COST_ID]}
    t = Tariff()
    fixed_hour = t.fixed_cost_per_day() / 24

    h1 = datetime.fromisoformat("2026-11-16T10:00:00+00:00")
    assert by[h1]["state"] == pytest.approx(fixed_hour + t.variable_cost(1.0), abs=1e-3)
    # New cycle on 17 Nov: bands reset, 2.5 m³ all in band 1.
    h2 = datetime.fromisoformat("2026-11-17T10:00:00+00:00")
    assert by[h2]["state"] == pytest.approx(fixed_hour + t.variable_cost(2.5), abs=1e-3)
    # 3 m³ more in the same cycle: 2.5 in band 1, 0.5 in band 2.
    h3 = datetime.fromisoformat("2026-11-20T10:00:00+00:00")
    assert by[h3]["state"] == pytest.approx(
        fixed_hour + t.variable_cost(5.5) - t.variable_cost(2.5), abs=1e-3
    )
    # An idle hour still carries the daily charges.
    assert by[h1 + timedelta(hours=1)]["state"] == pytest.approx(fixed_hour, abs=1e-4)


async def test_tariff_options(hass: HomeAssistant, aioclient_mock, entry):
    mock_login(aioclient_mock)
    mock_consumption(aioclient_mock, [], meters=[METER_ROW])
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["step_id"] == "init"
    values = Tariff().as_dict() | {"water_band_1": 0.65}
    result = await hass.config_entries.options.async_configure(result["flow_id"], values)
    await hass.async_block_till_done()
    assert entry.options["water_band_1"] == 0.65
    assert entry.runtime_data.tariff.water_band_1 == 0.65


async def test_cost_backfilled_when_upgrading(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    aioclient_mock,
    entry,
    freezer: FrozenDateTimeFactory,
):
    """Volume history from an older version exists; cost history must still cover it."""
    from homeassistant.components.recorder.models import (
        StatisticData,
        StatisticMeanType,
        StatisticMetaData,
    )
    from homeassistant.components.recorder.statistics import async_add_external_statistics

    freezer.move_to("2026-12-01T20:00:00+00:00")
    old = dt_util.parse_datetime("2026-11-01T10:00:00+00:00")
    last = dt_util.parse_datetime("2026-11-30T10:00:00+00:00")

    def meta(sid, unit, unit_class):
        return StatisticMetaData(
            mean_type=StatisticMeanType.NONE,
            has_sum=True,
            name=None,
            source="aguas_coimbra",
            statistic_id=sid,
            unit_class=unit_class,
            unit_of_measurement=unit,
        )

    # Older version: full volume history; cost only for the latest hours.
    async_add_external_statistics(
        hass,
        meta("aguas_coimbra:ab12345_water_consumption", "L", "volume"),
        [StatisticData(start=old, state=500, sum=500), StatisticData(start=last, state=1, sum=501)],
    )
    async_add_external_statistics(
        hass, meta(COST_ID, "EUR", None), [StatisticData(start=last, state=0.4, sum=0.4)]
    )
    await async_wait_recording_done(hass)

    mock_login(aioclient_mock)
    mock_consumption(
        aioclient_mock,
        [r("2026-11-01T10:00:00+00:00", 500), r("2026-11-30T10:00:00+00:00", 1)],
        meters=[METER_ROW],
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)

    rows = await get_instance(hass).async_add_executor_job(
        statistics_during_period, hass, old, old + timedelta(hours=1), {COST_ID}, "hour", None, {"state"}
    )
    assert rows.get(COST_ID), "cost history was not backfilled"
