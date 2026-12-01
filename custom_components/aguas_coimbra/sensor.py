"""Sensors for Águas de Coimbra.

The Energy dashboard uses the imported statistic, not these entities; these
are for dashboards and automations.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.const import UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import (
    AguasCoimbraConfigEntry,
    AguasCoimbraCoordinator,
    AguasCoimbraData,
)

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class AguasSensorDescription(SensorEntityDescription):
    """Sensor description with a value getter."""

    value_fn: Callable[[AguasCoimbraData], Any]


def _water(key: str, fn: Callable[[AguasCoimbraData], Any], icon: str) -> AguasSensorDescription:
    return AguasSensorDescription(
        key=key,
        translation_key=key,
        device_class=SensorDeviceClass.WATER,
        native_unit_of_measurement=UnitOfVolume.LITERS,
        suggested_display_precision=0,
        icon=icon,
        value_fn=fn,
    )


SENSORS: tuple[AguasSensorDescription, ...] = (
    AguasSensorDescription(
        key="last_reading_time",
        translation_key="last_reading_time",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda d: d.last_reading_time,
    ),
    _water("last_reading", lambda d: d.last_reading_liters, "mdi:water"),
    _water("yesterday", lambda d: d.yesterday, "mdi:water-outline"),
    _water("last_7_days", lambda d: d.last_7_days, "mdi:calendar-week"),
    _water("this_month", lambda d: d.this_month, "mdi:calendar-month"),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AguasCoimbraConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the sensors."""
    coordinator = entry.runtime_data
    async_add_entities(AguasSensor(coordinator, d) for d in SENSORS)


class AguasSensor(CoordinatorEntity[AguasCoimbraCoordinator], SensorEntity):
    """A value derived from the latest portal fetch."""

    _attr_has_entity_name = True
    entity_description: AguasSensorDescription

    def __init__(
        self, coordinator: AguasCoimbraCoordinator, description: AguasSensorDescription
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        meter = coordinator.meter_number
        self._attr_unique_id = f"{meter}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, meter)},
            name=f"Águas de Coimbra {meter}",
            manufacturer="Águas de Coimbra",
            model="Water meter",
            serial_number=meter,
            entry_type=DeviceEntryType.SERVICE,
            configuration_url="https://bdigital.aguasdecoimbra.pt",
        )

    @property
    def native_value(self) -> Any:
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.key == "last_reading_time":
            return {"energy_statistic_id": self.coordinator.statistic_id}
        return None
