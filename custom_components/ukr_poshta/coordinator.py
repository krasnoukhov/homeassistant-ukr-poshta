"""DataUpdateCoordinator for the Ukrposhta integration."""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import AuthFailed, UkrposhtaClient, UkrposhtaError
from .const import (
    CONF_BRANCHES,
    CONF_ENGLISH,
    CONF_PICKUP_CODE,
    DOMAIN,
    EVENT_PARCEL_STATUS,
    EXPIRY_WARNING,
    LOGIN_URL,
    STALE_AFTER,
    UPDATE_INTERVAL,
)
from .parcels import (
    Branch,
    Parcel,
    add_pickup,
    incoming_branches,
    parse_parcels,
    ready_by_branch,
)

_LOGGER = logging.getLogger(__name__)

STORE_VERSION = 1
SAVE_DELAY = 10
# An unchanged snapshot is rewritten only this often, so after a restart
# during an outage its time can be up to this much too old
SAVE_INTERVAL = timedelta(hours=1)


def issue_id(entry: ConfigEntry) -> str:
    return f"reauth_{entry.entry_id}"


def expiry_issue_id(entry: ConfigEntry) -> str:
    return f"token_expiring_{entry.entry_id}"


def entry_store(hass: HomeAssistant, entry: ConfigEntry) -> Store[dict]:
    """Branches, the last answer's parcels and their statuses."""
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
        # Status codes by Parcel.key; None until there is anything to compare
        self._statuses: dict[str, str] | None = None
        self._store = entry_store(hass, entry)
        self._stored: dict[str, Any] = {}
        self._saved: dict[str, Any] | None = None
        self._saved_at: datetime | None = None

    @property
    def tracked(self) -> set[str]:
        """Branch IDs picked in options; empty means all."""
        return set(self.config_entry.options.get(CONF_BRANCHES, []))

    def is_tracked(self, branch_id: str) -> bool:
        return not self.tracked or branch_id in self.tracked

    @property
    def english(self) -> bool:
        return bool(self.config_entry.options.get(CONF_ENGLISH, False))

    @property
    def show_pickup_code(self) -> bool:
        return bool(self.config_entry.options.get(CONF_PICKUP_CODE, False))

    @property
    def to_send(self) -> list[Parcel]:
        return [parcel for parcel in self.data or [] if parcel.to_send]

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

    @property
    def in_transit(self) -> list[Parcel]:
        """Incoming parcels on their way; only to picked branches if any."""
        tracked = self.tracked
        return [
            parcel
            for parcel in self.data or []
            if parcel.in_transit
            and (not tracked or (parcel.branch and parcel.branch.id in tracked))
        ]

    async def async_load(self) -> None:
        """Read what the last run kept; its parcels wait for async_restore."""
        self._stored = await self._store.async_load() or {}
        self.known_branches = {
            branch_id: Branch(**branch)
            for branch_id, branch in self._stored.get("branches", {}).items()
        }
        statuses = self._stored.get("statuses")
        self._statuses = dict(statuses) if statuses is not None else None

    def async_restore(self) -> bool:
        """Show the last run's parcels; tell whether there were any."""
        answered = self._stored.get("answered")
        if not answered:
            return False
        self.data = [Parcel.from_dict(x) for x in self._stored.get("parcels", [])]
        self.last_success = dt_util.parse_datetime(answered)
        return True

    @callback
    def _check_expiry(self) -> None:
        """Warn EXPIRY_WARNING ahead of the token's end; a newer token clears it."""
        entry = self.config_entry
        expires = self.client.token.expires
        left = expires - dt_util.utcnow()
        # Once it has ended the reauth repair takes over
        if left > EXPIRY_WARNING or left <= timedelta(0):
            ir.async_delete_issue(self.hass, DOMAIN, expiry_issue_id(entry))
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            expiry_issue_id(entry),
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="token_expiring",
            translation_placeholders={
                "name": entry.title,
                "date": dt_util.as_local(expires).date().isoformat(),
                "login_url": LOGIN_URL,
            },
        )

    async def _async_update_data(self) -> list[Parcel]:
        self._check_expiry()
        try:
            items = await self.client.async_get_shipments()
        except AuthFailed as err:
            raise auth_failed(self.hass, self.config_entry) from err
        except UkrposhtaError as err:
            raise UpdateFailed(f"{type(err).__name__}: {err}") from err

        ir.async_delete_issue(self.hass, DOMAIN, issue_id(self.config_entry))
        self.last_success = dt_util.utcnow()
        parcels = await self._async_add_pickup(parse_parcels(items))
        self.known_branches = {**self.known_branches, **incoming_branches(parcels)}
        self._fire_status_events(parcels)
        self._save(parcels)
        return parcels

    async def _async_add_pickup(self, parcels: list[Parcel]) -> list[Parcel]:
        """Locker codes and storage dates; only asked for while a parcel waits.

        Only the shipments are essential: if this fails, parcels keep what the
        last answer had.
        """
        if not any(parcel.ready for parcel in parcels):
            return parcels
        notifications = []
        try:
            notifications = await self.client.async_get_notifications()
        except UkrposhtaError as err:
            _LOGGER.debug("No notifications: %s: %s", type(err).__name__, err)
        return add_pickup(parcels, notifications, self.data or [])

    @callback
    def _async_refresh_finished(self) -> None:
        # HA tells entities only about the first of failures in a row, so they
        # wouldn't notice the parcels going stale
        if not self.last_update_success and self.last_success and not self.fresh:
            self.async_update_listeners()

    @callback
    def _fire_status_events(self, parcels: list[Parcel]) -> None:
        """Fire an event for each parcel whose status changed or that is new."""
        statuses = {parcel.key: parcel.current_status for parcel in parcels}
        previous, self._statuses = self._statuses, statuses
        if previous is None:
            # Nothing to compare the first update with
            return
        for parcel in parcels:
            before = previous.get(parcel.key)
            if before == parcel.current_status:
                continue
            self.hass.bus.async_fire(
                EVENT_PARCEL_STATUS,
                {
                    "entry_id": self.config_entry.entry_id,
                    "direction": "incoming"
                    if parcel.owner_role == "recipient"
                    else "sent",
                    "previous_status_code": before,
                    # Never with pickup_code: the recorder keeps events
                    **parcel.details(self.english),
                },
            )

    @callback
    def _save(self, parcels: list[Parcel]) -> None:
        """Keep the answer on disk, for a restart while Ukrposhta is down.

        Only parsed parcels, never the raw response with phones and addresses.
        """
        snapshot = {
            "branches": {k: asdict(v) for k, v in self.known_branches.items()},
            "parcels": [parcel.as_dict() for parcel in parcels],
            "statuses": self._statuses,
        }
        answered = self.last_success
        assert answered is not None
        if (
            snapshot == self._saved
            and self._saved_at
            and answered - self._saved_at < SAVE_INTERVAL
        ):
            return
        self._saved, self._saved_at = snapshot, answered
        self._store.async_delay_save(self._snapshot, SAVE_DELAY)

    def _snapshot(self) -> dict[str, Any]:
        assert self._saved is not None and self._saved_at is not None
        return {"answered": self._saved_at.isoformat(), **self._saved}

    async def async_shutdown(self) -> None:
        """Write the snapshot now, on unload.

        A delayed write still pending would land after the entry is removed
        and bring its file back.
        """
        await super().async_shutdown()
        if self._saved is not None:
            await self._store.async_save(self._snapshot())


type UkrposhtaConfigEntry = ConfigEntry[UkrposhtaCoordinator]
