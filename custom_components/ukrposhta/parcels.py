"""Turns Ukrposhta's shipments into parcels; nothing else reads the raw API."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from translitua import UkrainianKMU, translit

from .const import BRANCH_DELIVERY_TYPES, READY_CODES


@dataclass(frozen=True)
class Branch:
    """The post office a parcel goes to."""

    id: str
    number: str | None
    name: str
    address: str | None

    @property
    def title(self) -> str:
        """The name in Latin letters (Ukraine's official scheme)."""
        return translit(self.name, UkrainianKMU)


@dataclass(frozen=True)
class Parcel:
    """A shipment, carrier independent."""

    id: str
    number: str
    owner_role: str
    current_status: str
    status_name: str
    destination_service: str
    branch: Branch | None

    @property
    def ready(self) -> bool:
        """An incoming parcel waiting at its branch."""
        return (
            self.owner_role == "recipient"
            and self.current_status in READY_CODES
            and self.destination_service == "branch"
            and self.branch is not None
        )


def _str(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _oid(value: Any) -> str:
    return _str(value.get("$oid")) if isinstance(value, dict) else ""


def _branch(data: dict[str, Any]) -> Branch | None:
    office = data.get("recip_exec_subdiv")
    if not isinstance(office, dict):
        return None
    branch_id = _str(office.get("ext_id")) or _str(office.get("id"))
    if not branch_id:
        return None
    return Branch(
        id=branch_id,
        number=_str(data.get("recipientPostCode")) or None,
        name=_str(office.get("name_short")) or _str(office.get("name")) or branch_id,
        address=_str(office.get("address")) or None,
    )


def parse_parcel(item: Any) -> Parcel | None:
    """Map one shipment; None for what isn't one or was deleted."""
    if not isinstance(item, dict) or item.get("isDelete") is True:
        return None
    data = item.get("shipment_data")
    if not isinstance(data, dict):
        return None

    number = _str(item.get("barcode")) or _str(data.get("barcode"))
    parcel_id = _oid(item.get("_id")) or _oid(data.get("_id")) or number
    if not parcel_id:
        return None

    status = data.get("exec_status")
    status = status if isinstance(status, dict) else {}
    # Not every delivery type that isn't "to the branch" is known, so the
    # rest is "other" rather than "door"
    delivery_type = _str(data.get("deliveryType"))
    return Parcel(
        id=parcel_id,
        number=number,
        owner_role=_str(item.get("ownerType")),
        current_status=_str(status.get("code")),
        status_name=_str(status.get("name")),
        destination_service=(
            "branch" if delivery_type in BRANCH_DELIVERY_TYPES else "other"
        ),
        branch=_branch(data),
    )


def parse_parcels(items: list[Any]) -> list[Parcel]:
    """Map shipments, dropping repeats of a parcel (pages can shift)."""
    parcels: dict[tuple[str, str], Parcel] = {}
    for item in items:
        parcel = parse_parcel(item)
        if parcel is not None:
            parcels.setdefault((parcel.owner_role, parcel.number or parcel.id), parcel)
    return list(parcels.values())


def ready_by_branch(parcels: list[Parcel]) -> dict[str, list[Parcel]]:
    """Ready parcels grouped by branch ID."""
    result: dict[str, list[Parcel]] = {}
    for parcel in parcels:
        if parcel.ready and parcel.branch is not None:
            result.setdefault(parcel.branch.id, []).append(parcel)
    return result


def incoming_branches(parcels: list[Parcel]) -> dict[str, Branch]:
    """Branches incoming parcels go to, whatever their status."""
    return {
        parcel.branch.id: parcel.branch
        for parcel in parcels
        if parcel.owner_role == "recipient"
        and parcel.destination_service == "branch"
        and parcel.branch is not None
    }
