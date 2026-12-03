"""Billing and gas usage sensors for bound Nanchang Gas accounts."""

from __future__ import annotations

from collections.abc import Callable

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import UnitOfVolume
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import NcGasConfigEntry
from .const import DOMAIN
from .coordinator import NcGasCoordinator
from .readings import Reading

PRICE_UNIT = f"CNY/{UnitOfVolume.CUBIC_METERS}"

DESCRIPTIONS = (
    SensorEntityDescription(
        key="balance",
        translation_key="balance",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement="CNY",
    ),
    SensorEntityDescription(
        key="arrears",
        translation_key="arrears",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement="CNY",
    ),
    SensorEntityDescription(
        key="bill_amount",
        translation_key="bill_amount",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement="CNY",
    ),
    SensorEntityDescription(
        key="bill_gas_charge",
        translation_key="bill_gas_charge",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement="CNY",
    ),
    SensorEntityDescription(
        key="bill_average_price",
        translation_key="bill_average_price",
        native_unit_of_measurement=PRICE_UNIT,
        suggested_display_precision=4,
        icon="mdi:cash",
    ),
    *(
        SensorEntityDescription(
            key=key,
            translation_key=key,
            native_unit_of_measurement=PRICE_UNIT,
            suggested_display_precision=2,
            icon="mdi:cash",
        )
        for key in ("tier_1_price", "tier_2_price", "tier_3_price")
    ),
    SensorEntityDescription(
        key="bill_date",
        translation_key="bill_date",
        device_class=SensorDeviceClass.DATE,
    ),
    SensorEntityDescription(
        key="bill_usage",
        translation_key="bill_usage",
        native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        icon="mdi:fire",
    ),
    SensorEntityDescription(
        key="meter_balance",
        translation_key="meter_balance",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement="CNY",
    ),
    SensorEntityDescription(
        key="month_usage",
        translation_key="month_usage",
        native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        icon="mdi:fire",
    ),
    SensorEntityDescription(
        key="yesterday_usage",
        translation_key="yesterday_usage",
        native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        icon="mdi:fire",
    ),
    SensorEntityDescription(
        key="meter_total",
        translation_key="meter_total",
        device_class=SensorDeviceClass.GAS,
        native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        state_class=SensorStateClass.TOTAL_INCREASING,
    ),
    SensorEntityDescription(
        key="meter_read_at",
        translation_key="meter_read_at",
        device_class=SensorDeviceClass.TIMESTAMP,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NcGasConfigEntry,
    async_add_entities: Callable[[list[NcGasSensor]], None],
) -> None:
    """Expose the measurements returned for each bound account."""
    coordinator = entry.runtime_data
    added: set[tuple[str, str]] = set()

    @callback
    def add_new_sensors() -> None:
        entities = []
        for number, readings in coordinator.data.items():
            for description in DESCRIPTIONS:
                identity = (number, description.key)
                if description.key in readings and identity not in added:
                    added.add(identity)
                    entities.append(NcGasSensor(coordinator, number, description))
        if entities:
            async_add_entities(entities)

    add_new_sensors()
    entry.async_on_unload(coordinator.async_add_listener(add_new_sensors))


class NcGasSensor(CoordinatorEntity[NcGasCoordinator], SensorEntity):
    """A billing or consumption value for one gas account."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: NcGasCoordinator,
        number: str,
        description: SensorEntityDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._number = number
        self._attr_unique_id = f"{number}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, number)},
            manufacturer="南昌燃气",
            name=f"南昌燃气 {number}",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def available(self) -> bool:
        return (
            super().available
            and self.entity_description.key
            in self.coordinator.data.get(self._number, {})
        )

    @property
    def native_value(self) -> Reading:
        return self.coordinator.data.get(self._number, {}).get(
            self.entity_description.key
        )
