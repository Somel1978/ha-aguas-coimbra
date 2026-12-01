"""Diagnostics (Settings → Devices → Download diagnostics)."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant

from .coordinator import AguasCoimbraConfigEntry

TO_REDACT = {
    CONF_PASSWORD,
    CONF_USERNAME,
    "cil",
    "nif",
    "email",
    "morada",
    "address",
    "nome",
    "name",
    "localizacao",
    "codigoPostal",
    "telefone",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: AguasCoimbraConfigEntry
) -> dict[str, Any]:
    coordinator = entry.runtime_data
    return {
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "statistic_id": coordinator.statistic_id,
        "cost_statistic_id": coordinator.cost_statistic_id,
        "tariff": coordinator.tariff.as_dict(),
        "last_update_success": coordinator.last_update_success,
        "data": asdict(coordinator.data) if coordinator.data else None,
        "meter_key": asdict(coordinator.meter_key),
        "last_query": coordinator.last_query,
        "meters_on_contract": async_redact_data(coordinator.meters_raw, TO_REDACT),
        "last_raw_reading": async_redact_data(
            coordinator.last_raw_sample or {}, TO_REDACT
        ),
    }
