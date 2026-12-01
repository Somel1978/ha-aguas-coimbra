"""Config flow for Águas de Coimbra."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    AguasCoimbraApi,
    AguasCoimbraAuthError,
    AguasCoimbraError,
    find_meter,
    meter_keys,
    meter_label,
)
from .const import CONF_METER_NUMBER, CONF_SUBSCRIPTION_ID, DOMAIN
from .tariff import Tariff

_LOGGER = logging.getLogger(__name__)

USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_USERNAME): TextSelector(
            TextSelectorConfig(type=TextSelectorType.EMAIL, autocomplete="username")
        ),
        vol.Required(CONF_PASSWORD): TextSelector(
            TextSelectorConfig(
                type=TextSelectorType.PASSWORD, autocomplete="current-password"
            )
        ),
        vol.Optional(CONF_METER_NUMBER): str,
        vol.Optional(CONF_SUBSCRIPTION_ID): str,
    }
)
REAUTH_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_PASSWORD): TextSelector(
            TextSelectorConfig(
                type=TextSelectorType.PASSWORD, autocomplete="current-password"
            )
        ),
    }
)


def _subscription_label(sub: dict[str, Any]) -> str:
    """Best-effort human label; the portal's field names vary."""
    sub_id = str(sub.get("subscriptionId"))
    for key in ("address", "morada", "description", "descricao", "name", "nome"):
        if value := sub.get(key):
            return f"{sub_id} – {value}"
    return sub_id


class AguasCoimbraConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up a water meter."""

    VERSION = 2

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> TariffOptionsFlow:
        return TariffOptionsFlow()

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._subscriptions: list[dict[str, Any]] = []
        self._meters: list[dict[str, Any]] = []
        self._api: AguasCoimbraApi | None = None

    async def _login(self, username: str, password: str) -> AguasCoimbraApi:
        api = AguasCoimbraApi(async_get_clientsession(self.hass), username, password)
        await api.login()
        return api

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                self._api = await self._login(
                    user_input[CONF_USERNAME], user_input[CONF_PASSWORD]
                )
                subscriptions = (
                    []
                    if user_input.get(CONF_SUBSCRIPTION_ID)
                    else await self._api.get_subscriptions()
                )
            except AguasCoimbraAuthError:
                errors["base"] = "invalid_auth"
            except AguasCoimbraError:
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("Unexpected error during setup")
                errors["base"] = "unknown"
            else:
                self._data = {
                    CONF_USERNAME: user_input[CONF_USERNAME],
                    CONF_PASSWORD: user_input[CONF_PASSWORD],
                    CONF_METER_NUMBER: (user_input.get(CONF_METER_NUMBER) or "").strip(),
                }
                if sub_id := (user_input.get(CONF_SUBSCRIPTION_ID) or "").strip():
                    return await self._resolve_meter(sub_id)
                self._subscriptions = [
                    s for s in subscriptions if s.get("subscriptionId") is not None
                ]
                if len(self._subscriptions) == 1:
                    return await self._resolve_meter(
                        str(self._subscriptions[0]["subscriptionId"])
                    )
                if self._subscriptions:
                    return await self.async_step_pick_subscription()
                return await self.async_step_subscription()

        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_pick_subscription(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Several contracts on the account: let the user choose."""
        if user_input is not None:
            return await self._resolve_meter(user_input[CONF_SUBSCRIPTION_ID])
        options = [
            SelectOptionDict(value=str(s["subscriptionId"]), label=_subscription_label(s))
            for s in self._subscriptions
        ]
        return self.async_show_form(
            step_id="pick_subscription",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_SUBSCRIPTION_ID): SelectSelector(
                        SelectSelectorConfig(options=options)
                    )
                }
            ),
        )

    async def async_step_subscription(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Discovery found nothing: ask for the ID by hand."""
        if user_input is not None:
            return await self._resolve_meter(user_input[CONF_SUBSCRIPTION_ID].strip())
        return self.async_show_form(
            step_id="subscription",
            data_schema=vol.Schema({vol.Required(CONF_SUBSCRIPTION_ID): str}),
        )

    async def _resolve_meter(self, subscription_id: str) -> ConfigFlowResult:
        """Find the portal's meter number on the contract."""
        self._data[CONF_SUBSCRIPTION_ID] = subscription_id
        wanted = self._data[CONF_METER_NUMBER]
        try:
            assert self._api is not None
            self._meters = await self._api.get_meters(subscription_id)
        except AguasCoimbraError:
            self._meters = []
        if wanted and (found := find_meter(self._meters, wanted)):
            return await self._create(found.number)
        keys = meter_keys(self._meters)
        if len(keys) == 1:
            return await self._create(keys[0].number)
        if keys:
            return await self.async_step_pick_meter()
        if wanted:
            return await self._create(wanted)
        return await self.async_step_meter()

    async def async_step_pick_meter(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Several meters on the contract: let the user choose."""
        if user_input is not None:
            return await self._create(user_input[CONF_METER_NUMBER])
        options = [
            SelectOptionDict(value=key.number, label=meter_label(raw))
            for raw in self._meters
            for key in meter_keys([raw])
        ]
        return self.async_show_form(
            step_id="pick_meter",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_METER_NUMBER): SelectSelector(
                        SelectSelectorConfig(options=options)
                    )
                }
            ),
        )

    async def async_step_meter(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The portal listed no meters: ask for the number by hand."""
        if user_input is not None:
            return await self._create(user_input[CONF_METER_NUMBER].strip())
        return self.async_show_form(
            step_id="meter",
            data_schema=vol.Schema({vol.Required(CONF_METER_NUMBER): str}),
        )

    async def _create(self, meter: str) -> ConfigFlowResult:
        await self.async_set_unique_id(meter.lower())
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=f"Águas de Coimbra {meter}",
            data={**self._data, CONF_METER_NUMBER: meter},
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                await self._login(entry.data[CONF_USERNAME], user_input[CONF_PASSWORD])
            except AguasCoimbraAuthError:
                errors["base"] = "invalid_auth"
            except AguasCoimbraError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_PASSWORD: user_input[CONF_PASSWORD]}
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=REAUTH_SCHEMA,
            errors=errors,
            description_placeholders={"username": entry.data[CONF_USERNAME]},
        )


class TariffOptionsFlow(OptionsFlowWithReload):
    """Edit tariff prices (they change every year)."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        current = Tariff.from_options(dict(self.config_entry.options)).as_dict()
        number = NumberSelector(
            NumberSelectorConfig(min=0, max=1000, step="any", mode=NumberSelectorMode.BOX)
        )
        schema = vol.Schema(
            {vol.Required(key, default=value): number for key, value in current.items()}
        )
        return self.async_show_form(step_id="init", data_schema=schema)
