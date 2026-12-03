"""Set up Nanchang Gas with a customer portal login."""

from hashlib import sha256
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import SOURCE_REAUTH, ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import InvalidAuth, NcGasClient, PortalError
from .const import DOMAIN


class NcGasConfigFlow(ConfigFlow, domain=DOMAIN):
    """Validate credentials before adding a config entry."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self._login_form("user", user_input)

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self._login_form("reauth_confirm", user_input)

    async def _login_form(
        self, step_id: str, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        reauth = self.source == SOURCE_REAUTH
        errors: dict[str, str] = {}
        if user_input is not None:
            username = (
                self._get_reauth_entry().data[CONF_USERNAME]
                if reauth
                else user_input[CONF_USERNAME].strip()
            )
            password = user_input[CONF_PASSWORD]
            if not username or not password:
                errors["base"] = "invalid_auth"
            else:
                entry_data = {CONF_USERNAME: username, CONF_PASSWORD: password}
                await self.async_set_unique_id(sha256(username.encode()).hexdigest())
                if reauth:
                    self._abort_if_unique_id_mismatch()
                else:
                    self._abort_if_unique_id_configured()
                client = NcGasClient(
                    async_get_clientsession(self.hass), username, password
                )
                try:
                    has_accounts = await client.validate()
                except InvalidAuth:
                    errors["base"] = "invalid_auth"
                except PortalError:
                    errors["base"] = "cannot_connect"
                else:
                    if reauth:
                        return self.async_update_reload_and_abort(
                            self._get_reauth_entry(), data_updates=entry_data
                        )
                    if has_accounts:
                        return self.async_create_entry(
                            title=f"南昌燃气 · {username[-4:]}", data=entry_data
                        )
                    errors["base"] = "no_accounts"

        fields = {}
        if not reauth:
            fields[vol.Required(CONF_USERNAME)] = TextSelector(
                TextSelectorConfig(type=TextSelectorType.TEL)
            )
        fields[vol.Required(CONF_PASSWORD)] = TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD)
        )
        return self.async_show_form(
            step_id=step_id, data_schema=vol.Schema(fields), errors=errors
        )
