"""DataUpdateCoordinator for the Ukrposhta integration."""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import AuthFailed, UkrposhtaClient, UkrposhtaError
from .const import CONF_BRANCHES, DOMAIN, LOGIN_URL, STALE_AFTER, UPDATE_INTERVAL
from .parcels import Branch, Parcel, incoming_branches, parse_parcels, ready_by_branch

_LOGGER = logging.getLogger(__name__)

STORE_VERSION = 1


def issue_id(entry: ConfigEntry) -> str:
    return f"reauth_{entry.entry_id}"


def branches_store(hass: HomeAssistant, entry: ConfigEntry) -> Store[dict]:
    return Store(hass, STORE_VERSION, f"{DOMAIN}.{entry.entry_id}")


def auth_failed(hass: HomeAssistant, entry: ConfigEntry) -> ConfigEntryAuthFailed:
    """Raise this to start reauth; also files a repair with how to get a token."""
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id(entry),
        is_fixable=False,
        severity=ir.IssueSeverity.ERROR,
        translation_key="reauth_required",
        translation_placeholders={"name": entry.title, "login_url": LOGIN_URL},
    )
    return ConfigEntryAuthFailed("Ukrposhta token rejected or expired")


class UkrposhtaCoordinator(DataUpdateCoordinator[list[Parcel]]):
    """Polls the account's shipments."""

    config_entry: UkrposhtaConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, client: UkrposhtaClient
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
        )
        self.client = client
        self.last_success: datetime | None = None
        # Every branch incoming parcels went to, so sensors come back after a
        # restart while their branch has nothing ready
        self.known_branches: dict[str, Branch] = {}
        self._store = branches_store(hass, entry)

    @property
    def tracked(self) -> set[str]:
        """Branch IDs picked in options; empty means all."""
        return set(self.config_entry.options.get(CONF_BRANCHES, []))

    def is_tracked(self, branch_id: str) -> bool:
        return not self.tracked or branch_id in self.tracked

    @property
    def fresh(self) -> bool:
        """Data to show: not past STALE_AFTER and the token still accepted."""
        if self.last_success is None:
            return False
        if not self.last_update_success and isinstance(
            self.last_exception, ConfigEntryAuthFailed
        ):
            return False
        return dt_util.utcnow() - self.last_success < STALE_AFTER

    @property
    def ready(self) -> dict[str, list[Parcel]]:
        return ready_by_branch(self.data or [])

    async def async_load_branches(self) -> None:
        stored = await self._store.async_load() or {}
        self.known_branches = {
            branch_id: Branch(**branch)
            for branch_id, branch in stored.get("branches", {}).items()
        }

    async def _async_update_data(self) -> list[Parcel]:
        try:
            items = await self.client.async_get_shipments()
        except AuthFailed as err:
            raise auth_failed(self.hass, self.config_entry) from err
        except UkrposhtaError as err:
            # HA tells entities only about the first of failures in a row
            if self.last_success is not None and not self.fresh:
                self.async_update_listeners()
            raise UpdateFailed(f"{type(err).__name__}: {err}") from err

        ir.async_delete_issue(self.hass, DOMAIN, issue_id(self.config_entry))
        self.last_success = dt_util.utcnow()
        parcels = parse_parcels(items)

        branches = {**self.known_branches, **incoming_branches(parcels)}
        if branches != self.known_branches:
            self.known_branches = branches
            self._store.async_delay_save(
                lambda: {"branches": {k: asdict(v) for k, v in branches.items()}}
            )
        return parcels


type UkrposhtaConfigEntry = ConfigEntry[UkrposhtaCoordinator]
