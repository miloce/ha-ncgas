"""Nanchang Gas Home Assistant integration."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .coordinator import NcGasCoordinator

type NcGasConfigEntry = ConfigEntry[NcGasCoordinator]
PLATFORMS = [Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: NcGasConfigEntry) -> bool:
    """Start polling and set up the sensors for this login."""
    coordinator = NcGasCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: NcGasConfigEntry) -> bool:
    """Unload the sensors and stop polling."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
