"""Shared fixtures."""


import pytest

from homeassistant.const import CONF_PASSWORD, CONF_USERNAME

from custom_components.aguas_coimbra.const import (
    CONF_METER_NUMBER,
    CONF_SUBSCRIPTION_ID,
    DOMAIN,
    ENDPOINT_CONSUMPTION,
    ENDPOINT_LOGIN,
    ENDPOINT_METERS,
    ENDPOINT_SUBSCRIPTIONS,
)
from pytest_homeassistant_custom_component.common import MockConfigEntry

ENTRY_DATA = {
    CONF_USERNAME: "pedro@example.com",
    CONF_PASSWORD: "secret",
    CONF_METER_NUMBER: "AB12345",
    CONF_SUBSCRIPTION_ID: "999",
}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(recorder_mock, enable_custom_integrations):
    yield


@pytest.fixture
def entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN, data=ENTRY_DATA, unique_id="ab12345", version=2
    )


def mock_login(aioclient_mock, ok: bool = True) -> None:
    aioclient_mock.post(
        ENDPOINT_LOGIN,
        status=200,
        headers={"X-Auth-Token": "tok"} if ok else {},
        json={},
    )


def mock_subs(aioclient_mock, subs) -> None:
    aioclient_mock.get(ENDPOINT_SUBSCRIPTIONS, json=subs)


def mock_consumption(aioclient_mock, readings, meters=None) -> None:
    aioclient_mock.get(ENDPOINT_METERS, json=meters or [])
    aioclient_mock.get(ENDPOINT_CONSUMPTION, json=readings)
