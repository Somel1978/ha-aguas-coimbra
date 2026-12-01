"""The Águas de Coimbra integration."""

from __future__ import annotations

from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import AguasCoimbraApi
from .const import DOMAIN
from .coordinator import AguasCoimbraConfigEntry, AguasCoimbraCoordinator

PLATFORMS: list[Platform] = [Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: AguasCoimbraConfigEntry) -> bool:
    """Set up a meter from a config entry."""
    api = AguasCoimbraApi(
        async_get_clientsession(hass),
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD],
    )
    coordinator = AguasCoimbraCoordinator(hass, entry, api)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    _remove_stale_registry_entries(hass, entry, coordinator.meter_number)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AguasCoimbraConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


def _remove_stale_registry_entries(
    hass: HomeAssistant, entry: AguasCoimbraConfigEntry, meter: str
) -> None:
    """Drop entities/devices left from a previous meter number on this entry."""
    ent_reg = er.async_get(hass)
    for ent in er.async_entries_for_config_entry(ent_reg, entry.entry_id):
        if not ent.unique_id.startswith(f"{meter}_"):
            ent_reg.async_remove(ent.entity_id)
    dev_reg = dr.async_get(hass)
    for dev in dr.async_entries_for_config_entry(dev_reg, entry.entry_id):
        if (DOMAIN, meter) not in dev.identifiers:
            dev_reg.async_update_device(dev.id, remove_config_entry_id=entry.entry_id)
