"""Nanchang Gas Home Assistant integration."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .coordinator import NcGasCoordinator

type NcGasConfigEntry = ConfigEntry[NcGasCoordinator]
PLATFORMS = [Platform.SENSOR]
# Billing-history sensors from earlier releases are no longer produced.
REMOVED_KEYS = (
    "balance",
    "arrears",
    "bill_amount",
    "bill_gas_charge",
    "bill_average_price",
    "bill_date",
    "bill_usage",
    "meter_read_date",
    "tier_1_price",
    "tier_2_price",
    "tier_3_price",
)


def _drop_removed_entities(hass: HomeAssistant, entry: NcGasConfigEntry) -> None:
    """Delete registry entries this version no longer creates."""
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        unique_id = entity.unique_id or ""
        if any(unique_id.endswith(f"_{key}") for key in REMOVED_KEYS):
            registry.async_remove(entity.entity_id)


async def async_setup_entry(hass: HomeAssistant, entry: NcGasConfigEntry) -> bool:
    """Start polling and set up the sensors for this login."""
    _drop_removed_entities(hass, entry)
    coordinator = NcGasCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: NcGasConfigEntry) -> bool:
    """Unload the sensors and stop polling."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
