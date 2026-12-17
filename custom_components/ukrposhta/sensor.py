"""Sensors: ready-to-pick-up parcels per branch."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import UkrposhtaConfigEntry, UkrposhtaCoordinator
from .parcels import Branch, Parcel


def _unique_id(coordinator: UkrposhtaCoordinator, branch_id: str) -> str:
    return f"{coordinator.client.token.account_id}_{branch_id}"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: UkrposhtaConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add a sensor once its branch first has a ready parcel, and keep it."""
    coordinator = entry.runtime_data
    registry = er.async_get(hass)
    added: set[str] = set()

    @callback
    def _add_new() -> None:
        ready = coordinator.ready
        new = [
            branch
            for branch_id, branch in coordinator.known_branches.items()
            if branch_id not in added
            and (
                registry.async_get_entity_id(
                    Platform.SENSOR, DOMAIN, _unique_id(coordinator, branch_id)
                )
                or (branch_id in ready and coordinator.is_tracked(branch_id))
            )
        ]
        if new:
            added.update(branch.id for branch in new)
            async_add_entities(DeliveredParcelsSensor(coordinator, b) for b in new)

    _add_new()
    entry.async_on_unload(coordinator.async_add_listener(_add_new))


class DeliveredParcelsSensor(CoordinatorEntity[UkrposhtaCoordinator], SensorEntity):
    """Parcels waiting at a branch; unavailable while there are none."""

    _attr_has_entity_name = True
    _attr_icon = "mdi:package-down"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: UkrposhtaCoordinator, branch: Branch) -> None:
        super().__init__(coordinator)
        self._branch_id = branch.id
        self._attr_name = f"Delivered parcels in {branch.title}"
        self._attr_unique_id = _unique_id(coordinator, branch.id)
        entry = coordinator.config_entry
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.client.token.account_id)},
            name=entry.title,
            manufacturer="Ukrposhta",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def _parcels(self) -> list[Parcel]:
        return self.coordinator.ready.get(self._branch_id, [])

    @property
    def available(self) -> bool:
        """Keep the last known parcels through outages (see STALE_AFTER)."""
        return (
            self.coordinator.fresh
            and self.coordinator.is_tracked(self._branch_id)
            and bool(self._parcels)
        )

    @property
    def native_value(self) -> int:
        return len(self._parcels)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        branch = self.coordinator.known_branches[self._branch_id]
        return {
            "parcels": [parcel.number for parcel in self._parcels],
            "postcode": branch.number,
            "address": branch.address,
        }
