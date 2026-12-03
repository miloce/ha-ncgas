"""Poll the Nanchang Gas portal once per account group."""

import logging
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import InvalidAuth, NcGasClient, PortalError
from .const import DOMAIN
from .readings import Reading

_LOGGER = logging.getLogger(__name__)


class NcGasCoordinator(DataUpdateCoordinator[dict[str, dict[str, Reading]]]):
    """Fetch each meter once and share its readings across the sensors."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            config_entry=entry,
            update_interval=timedelta(hours=1),
            always_update=False,
        )
        self.client = NcGasClient(
            async_get_clientsession(hass),
            entry.data[CONF_USERNAME],
            entry.data[CONF_PASSWORD],
        )

    async def _async_update_data(self) -> dict[str, dict[str, Reading]]:
        try:
            return await self.client.fetch()
        except InvalidAuth as err:
            raise ConfigEntryAuthFailed from err
        except PortalError as err:
            # Portal errors expose an endpoint or status, never response contents.
            raise UpdateFailed(str(err)) from err
