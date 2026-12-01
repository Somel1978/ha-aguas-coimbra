"""Meter code resolution."""

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.aguas_coimbra.api import MeterKey, find_meter
from custom_components.aguas_coimbra.const import ENDPOINT_CONSUMPTION

from .conftest import mock_consumption, mock_login


def test_find_meter_nested_and_zero_padded():
    meters = [
        {"chaveContador": {"numeroContador": "000999", "codigoMarca": "XX", "codigoProduto": "AG"}},
        {"chaveContador": {"numeroContador": "00208196", "codigoMarca": "SE", "codigoProduto": "AG"}},
    ]
    assert find_meter(meters, "208196") == MeterKey("00208196", "SE", "AG")


def test_find_meter_flat_and_missing():
    assert find_meter([{"numeroContador": 5, "codigoMarca": "ZZ"}], "5") == MeterKey("5", "ZZ", "AG")
    assert find_meter([{"numeroContador": 5}], "6") is None


async def test_consumption_uses_resolved_codes(hass: HomeAssistant, aioclient_mock, entry):
    mock_login(aioclient_mock)
    mock_consumption(
        aioclient_mock,
        [],
        meters=[{"chaveContador": {"numeroContador": "0AB12345", "codigoMarca": "SE", "codigoProduto": "AG"}}],
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    calls = [c for c in aioclient_mock.mock_calls if str(c[1]).startswith(ENDPOINT_CONSUMPTION)]
    assert calls
    query = calls[-1][1].query
    assert query["codigoMarca"] == "SE"
    assert query["numeroContador"] == "0AB12345"


async def test_entry_adopts_only_meter_and_cleans_up(hass: HomeAssistant, aioclient_mock, entry):
    """An entry created with the client number fixes itself."""
    entry.add_to_hass(hass)
    ent_reg = er.async_get(hass)
    old = ent_reg.async_get_or_create(
        "sensor", "aguas_coimbra", "AB12345_yesterday", config_entry=entry
    )
    mock_login(aioclient_mock)
    mock_consumption(
        aioclient_mock,
        [],
        meters=[{"chaveContador": {"numeroContador": "21IA093332", "codigoMarca": "AF", "codigoProduto": "AG"}}],
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.data["meter_number"] == "21IA093332"
    assert entry.unique_id == "21ia093332"
    assert entry.title == "Águas de Coimbra 21IA093332"
    assert entry.runtime_data.statistic_id == "aguas_coimbra:21ia093332_water_consumption"
    assert ent_reg.async_get(old.entity_id) is None
    assert hass.states.get("sensor.aguas_de_coimbra_21ia093332_yesterday") is not None
