"""Config flow for the Ukrposhta integration."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_ACCESS_TOKEN, CONF_CLIENT_ID, CONF_NAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    ApiError,
    AuthFailed,
    CannotConnect,
    InvalidToken,
    Token,
    UkrposhtaClient,
    clean,
    decode_token,
)
from .const import (
    CONF_BRANCHES,
    CONF_ENGLISH,
    CONF_PICKUP_CODE,
    DOMAIN,
    LOGIN_URL,
)
from .coordinator import issue_id

_LOGGER = logging.getLogger(__name__)

SECRET = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
TOKEN_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_ACCESS_TOKEN): SECRET,
        vol.Required(CONF_CLIENT_ID): SECRET,
    }
)
USER_SCHEMA = vol.Schema({vol.Required(CONF_NAME, default="Ukrposhta"): str}).extend(
    TOKEN_SCHEMA.schema
)


async def _async_validate(
    hass: HomeAssistant, user_input: dict[str, Any]
) -> tuple[Token | None, dict[str, Any], dict[str, str]]:
    """Check the token offline, then read the first page of shipments.

    Returns the token, the data to store and the form errors.
    """
    try:
        token = decode_token(clean(user_input[CONF_ACCESS_TOKEN]))
    except InvalidToken:
        return None, {}, {CONF_ACCESS_TOKEN: "invalid_token"}
    if token.kind == "Refresh":
        return None, {}, {CONF_ACCESS_TOKEN: "refresh_token"}
    if token.expired:
        return None, {}, {CONF_ACCESS_TOKEN: "token_expired"}

    data = {
        CONF_ACCESS_TOKEN: token.value,
        CONF_CLIENT_ID: clean(user_input[CONF_CLIENT_ID]),
    }
    client = UkrposhtaClient(async_get_clientsession(hass), token, data[CONF_CLIENT_ID])
    try:
        await client.async_validate()
    except AuthFailed:
        return None, {}, {"base": "invalid_auth"}
    except CannotConnect:
        return None, {}, {"base": "cannot_connect"}
    except ApiError as err:
        # A wrong client ID is a 500
        return None, {}, {"base": "server_error" if err.status >= 500 else "api_error"}
    except Exception:
        _LOGGER.exception("Unexpected error checking the token")
        return None, {}, {"base": "unknown"}
    return token, data, {}


class UkrposhtaConfigFlow(ConfigFlow, domain=DOMAIN):
    """One entry per Ukrposhta account."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return UkrposhtaOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            token, data, errors = await _async_validate(self.hass, user_input)
            if token is not None:
                await self.async_set_unique_id(token.account_id)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=user_input[CONF_NAME],
                    data=data,
                    options={CONF_ENGLISH: self.hass.config.language != "uk"},
                )

        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                USER_SCHEMA, {CONF_NAME: (user_input or {}).get(CONF_NAME)}
            ),
            errors=errors,
            description_placeholders={"login_url": LOGIN_URL},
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
            token, data, errors = await _async_validate(self.hass, user_input)
            if token is not None:
                await self.async_set_unique_id(token.account_id)
                self._abort_if_unique_id_mismatch(reason="wrong_account")
                ir.async_delete_issue(self.hass, DOMAIN, issue_id(entry))
                return self.async_update_reload_and_abort(entry, data=data)

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=TOKEN_SCHEMA,
            errors=errors,
            description_placeholders={"login_url": LOGIN_URL, "name": entry.title},
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Paste a newer token, e.g. before the current one ends."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            token, data, errors = await _async_validate(self.hass, user_input)
            if token is not None:
                await self.async_set_unique_id(token.account_id)
                self._abort_if_unique_id_mismatch(reason="wrong_account")
                return self.async_update_reload_and_abort(entry, data=data)

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=TOKEN_SCHEMA,
            errors=errors,
            description_placeholders={"login_url": LOGIN_URL, "name": entry.title},
        )


class UkrposhtaOptionsFlow(OptionsFlowWithReload):
    """Pick the branches to have sensors for, the language and locker codes."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(
                data={
                    CONF_BRANCHES: user_input.get(CONF_BRANCHES, []),
                    CONF_ENGLISH: user_input.get(CONF_ENGLISH, False),
                    CONF_PICKUP_CODE: user_input.get(CONF_PICKUP_CODE, False),
                }
            )

        entry = self.config_entry
        if entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="not_loaded")

        selected: list[str] = entry.options.get(CONF_BRANCHES, [])
        branches = entry.runtime_data.known_branches
        options = sorted(
            (
                SelectOptionDict(
                    value=branch.id,
                    label=" · ".join(x for x in (branch.title, branch.address) if x),
                )
                for branch in branches.values()
            ),
            key=lambda x: x["label"],
        )
        # A picked branch Ukrposhta no longer lists stays pickable
        options += [
            SelectOptionDict(value=x, label=x) for x in selected if x not in branches
        ]
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_BRANCHES, default=selected): SelectSelector(
                        SelectSelectorConfig(
                            options=options,
                            multiple=True,
                            mode=SelectSelectorMode.LIST,
                        )
                    ),
                    vol.Optional(
                        CONF_ENGLISH, default=entry.options.get(CONF_ENGLISH, False)
                    ): bool,
                    vol.Optional(
                        CONF_PICKUP_CODE,
                        default=entry.options.get(CONF_PICKUP_CODE, False),
                    ): bool,
                }
            ),
        )
