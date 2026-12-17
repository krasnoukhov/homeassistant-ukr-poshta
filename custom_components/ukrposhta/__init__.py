"""The Ukrposhta integration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ACCESS_TOKEN, CONF_CLIENT_ID, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import InvalidToken, UkrposhtaClient, decode_token
from .const import DOMAIN
from .coordinator import (
    UkrposhtaConfigEntry,
    UkrposhtaCoordinator,
    auth_failed,
    branches_store,
    issue_id,
)

PLATFORMS = [Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: UkrposhtaConfigEntry) -> bool:
    """Set up Ukrposhta from a config entry."""
    try:
        token = decode_token(entry.data[CONF_ACCESS_TOKEN])
    except InvalidToken as err:
        raise auth_failed(hass, entry) from err

    client = UkrposhtaClient(
        async_get_clientsession(hass), token, entry.data[CONF_CLIENT_ID]
    )
    coordinator = UkrposhtaCoordinator(hass, entry, client)
    await coordinator.async_load_branches()
    # Auth failures start reauth; anything else retries the setup
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: UkrposhtaConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Forget the entry's branches and its repair."""
    await branches_store(hass, entry).async_remove()
    ir.async_delete_issue(hass, DOMAIN, issue_id(entry))
