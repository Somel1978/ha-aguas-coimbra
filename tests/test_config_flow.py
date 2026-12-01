"""Config flow tests."""

from homeassistant import config_entries
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.aguas_coimbra.const import (
    CONF_METER_NUMBER,
    CONF_SUBSCRIPTION_ID,
    DOMAIN,
)

from .conftest import mock_consumption, mock_login, mock_subs

USER = {
    CONF_USERNAME: "pedro@example.com",
    CONF_PASSWORD: "secret",
    CONF_METER_NUMBER: " AB12345 ",
}


async def _start(hass):
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )


async def test_single_subscription_autodiscovered(hass: HomeAssistant, aioclient_mock):
    mock_login(aioclient_mock)
    mock_subs(aioclient_mock, [{"subscriptionId": 123}])
    mock_consumption(aioclient_mock, [])
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_SUBSCRIPTION_ID] == "123"
    assert result["data"][CONF_METER_NUMBER] == "AB12345"
    assert result["result"].unique_id == "ab12345"


async def test_multiple_subscriptions_pick(hass: HomeAssistant, aioclient_mock):
    mock_login(aioclient_mock)
    mock_subs(aioclient_mock, [{"subscriptionId": 1, "morada": "Rua A"}, {"subscriptionId": 2}])
    mock_consumption(aioclient_mock, [])
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER)
    assert result["step_id"] == "pick_subscription"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_SUBSCRIPTION_ID: "2"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_SUBSCRIPTION_ID] == "2"


async def test_no_subscription_manual(hass: HomeAssistant, aioclient_mock):
    mock_login(aioclient_mock)
    mock_subs(aioclient_mock, [])
    mock_consumption(aioclient_mock, [])
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER)
    assert result["step_id"] == "subscription"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_SUBSCRIPTION_ID: " 77 "}
    )
    assert result["data"][CONF_SUBSCRIPTION_ID] == "77"


async def test_bad_credentials(hass: HomeAssistant, aioclient_mock):
    mock_login(aioclient_mock, ok=False)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}


async def test_already_configured(hass: HomeAssistant, aioclient_mock, entry):
    entry.add_to_hass(hass)
    mock_login(aioclient_mock)
    mock_subs(aioclient_mock, [{"subscriptionId": 999}])
    mock_consumption(aioclient_mock, [])
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth(hass: HomeAssistant, aioclient_mock, entry):
    entry.add_to_hass(hass)
    mock_login(aioclient_mock)
    mock_consumption(aioclient_mock, [])
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "new"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_PASSWORD] == "new"


async def test_meter_discovered_from_contract(hass: HomeAssistant, aioclient_mock):
    mock_login(aioclient_mock)
    mock_subs(aioclient_mock, [{"subscriptionId": 6148}])
    mock_consumption(
        aioclient_mock,
        [],
        meters=[{"chaveContador": {"numeroContador": "21IA093332", "codigoMarca": "AF", "codigoProduto": "AG"}}],
    )
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERNAME: "a@b.pt", CONF_PASSWORD: "x"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_METER_NUMBER] == "21IA093332"
    assert result["title"] == "Águas de Coimbra 21IA093332"


async def test_wrong_meter_number_replaced_by_only_meter(hass: HomeAssistant, aioclient_mock):
    mock_login(aioclient_mock)
    mock_subs(aioclient_mock, [{"subscriptionId": 6148}])
    mock_consumption(
        aioclient_mock,
        [],
        meters=[{"chaveContador": {"numeroContador": "21IA093332", "codigoMarca": "AF"}}],
    )
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERNAME: "a@b.pt", CONF_PASSWORD: "x", CONF_METER_NUMBER: "208196"}
    )
    assert result["data"][CONF_METER_NUMBER] == "21IA093332"


async def test_several_meters_pick(hass: HomeAssistant, aioclient_mock):
    mock_login(aioclient_mock)
    mock_subs(aioclient_mock, [{"subscriptionId": 6148}])
    mock_consumption(
        aioclient_mock,
        [],
        meters=[
            {"chaveContador": {"numeroContador": "M1"}, "descMarca": "REG"},
            {"chaveContador": {"numeroContador": "M2"}},
        ],
    )
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERNAME: "a@b.pt", CONF_PASSWORD: "x"}
    )
    assert result["step_id"] == "pick_meter"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_METER_NUMBER: "M2"}
    )
    assert result["data"][CONF_METER_NUMBER] == "M2"
