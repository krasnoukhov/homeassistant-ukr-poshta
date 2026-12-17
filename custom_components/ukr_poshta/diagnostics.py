"""Diagnostics: counts and statuses only, no token, IDs or parcels."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from .coordinator import UkrposhtaConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: UkrposhtaConfigEntry
) -> dict[str, Any]:
    coordinator = entry.runtime_data
    client = coordinator.client
    parcels = coordinator.data or []
    return {
        "token": {
            "fingerprint": client.token.fingerprint,
            "expires": client.token.expires.isoformat(),
        },
        "last_http_status": client.last_status,
        "records": client.last_count,
        "last_success": (
            coordinator.last_success.isoformat() if coordinator.last_success else None
        ),
        "last_update_success": coordinator.last_update_success,
        "parcels": len(parcels),
        "ready": sum(len(x) for x in coordinator.ready.values()),
        "in_transit": len(coordinator.in_transit),
        "statuses": sorted({x.current_status for x in parcels}),
        "branches": len(coordinator.known_branches),
        "tracked_branches": len(coordinator.tracked),
    }
