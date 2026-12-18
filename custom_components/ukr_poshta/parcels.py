"""Turns Ukrposhta's shipments into parcels; nothing else reads the raw API."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from datetime import UTC, datetime
import re
from typing import Any

from translitua import UkrainianKMU, translit

from .const import (
    BRANCH_DELIVERY_TYPES,
    CATEGORY_ENGLISH,
    CREATED_CATEGORY,
    IN_TRANSIT_CATEGORY,
    LOCKER_OFFICE_TYPE,
    READY_CODES,
)

DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


@dataclass(frozen=True)
class Branch:
    """The post office a parcel goes to."""

    id: str
    number: str | None
    name: str
    address: str | None

    @property
    def title(self) -> str:
        """Place and postcode in Latin letters: "Київ 1", 01001 → "Kyiv 01001".

        The name's number goes only when the postcode ends with it, so other
        names (lockers, say) stay whole.
        """
        name = self.name
        if self.number:
            place, _, number = name.rpartition(" ")
            if place and number.isdigit() and self.number.endswith(number):
                name = place
            name = f"{name} {self.number}"
        return translit(name, UkrainianKMU)


@dataclass(frozen=True)
class Parcel:
    """A shipment, carrier independent."""

    id: str
    number: str
    owner_role: str
    current_status: str
    status_name: str
    # Ukrposhta's own grouping of statuses: inTransit, arrivedToOffice, ...
    category: str
    destination_service: str
    branch: Branch | None
    # When the record last changed, likely but not surely the status
    updated: datetime | None = None
    created: datetime | None = None
    sender: str | None = None
    origin: str | None = None
    kind: str | None = None
    declared_value: float | None = None
    to_pay: float | None = None
    # planDateDelivery
    expected: datetime | None = None
    recipient: str | None = None
    # Where a parcel without a branch yet goes: city and postcode
    destination: str | None = None
    # Where Ukrposhta lets it be redirected now: branch, locker, address
    redirect_to: tuple[str, ...] = ()

    @property
    def key(self) -> str:
        """Tells parcels apart, also in storage."""
        return f"{self.owner_role}:{self.number or self.id}"

    @property
    def ready(self) -> bool:
        """An incoming parcel waiting at its branch."""
        return (
            self.owner_role == "recipient"
            and self.current_status in READY_CODES
            and self.destination_service == "branch"
            and self.branch is not None
        )

    @property
    def in_transit(self) -> bool:
        """An incoming parcel on its way, wherever it goes."""
        return self.owner_role == "recipient" and self.category == IN_TRANSIT_CATEGORY

    @property
    def to_send(self) -> bool:
        """Made in the account, not handed over yet."""
        return self.owner_role == "sender" and self.category == CREATED_CATEGORY

    def details(self, english: bool = False) -> dict[str, Any]:
        """What the sensors' details attribute and the status event show."""
        branch = self.branch
        status, origin = self.status_name, self.origin
        if english:
            status = CATEGORY_ENGLISH.get(self.category, status)
            origin = translit(origin, UkrainianKMU) if origin else None
        return {
            "number": self.number,
            "status": status,
            "status_code": self.current_status,
            "category": self.category,
            "updated": _iso(self.updated),
            "created": _iso(self.created),
            "expected": _iso(self.expected),
            "sender": self.sender,
            "recipient": self.recipient,
            "from": origin,
            "to": branch.title if branch else self.destination,
            "postcode": branch.number if branch else None,
            "type": self.kind,
            "declared_value": self.declared_value,
            "to_pay": self.to_pay,
            "redirect_to": list(self.redirect_to),
        }

    def as_dict(self) -> dict[str, Any]:
        """For storage."""
        return {
            **asdict(self),
            **{key: _iso(getattr(self, key)) for key in DATES},
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Parcel:
        # Skips what older versions stored and this one doesn't have
        known = {field.name for field in fields(cls)}
        branch = data.get("branch")
        return cls(
            **{
                **{key: value for key, value in data.items() if key in known},
                "branch": Branch(**branch) if branch else None,
                "redirect_to": tuple(data.get("redirect_to") or ()),
                **{key: _from_iso(data.get(key)) for key in DATES},
            }
        )


DATES = ("updated", "created", "expected")


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _from_iso(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _str(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _name(value: Any) -> str:
    # Ukrposhta writes "-" for a missing patronymic
    return re.sub(r"(\s+-)+$", "", _str(value))


def _oid(value: Any) -> str:
    return _str(value.get("$oid")) if isinstance(value, dict) else ""


def _date(value: Any) -> datetime | None:
    """A "2026-12-17 10:55:46" date as UTC.

    createDate equals the record's createdAt, which is UTC.
    """
    try:
        return datetime.strptime(_str(value), DATE_FORMAT).replace(tzinfo=UTC)
    except ValueError:
        return None


def _amount(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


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


def _redirect_to(item: dict[str, Any]) -> tuple[str, ...]:
    """From shipmentManagmentTest.redirection, the app's own check."""
    checks = item.get("shipmentManagmentTest")
    rule = checks.get("redirection") if isinstance(checks, dict) else None
    if not isinstance(rule, dict) or rule.get("IsAllowed") is not True:
        return ()
    forbidden = rule.get("ForbiddenDepartmentTypes")
    forbidden = forbidden if isinstance(forbidden, list) else []
    result = []
    if rule.get("AllowPostoffice") is True:
        result.append("branch")
        if LOCKER_OFFICE_TYPE not in forbidden:
            result.append("locker")
    if rule.get("AllowAddress") is True:
        result.append("address")
    return tuple(result)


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
    category = data.get("status")
    category = category if isinstance(category, dict) else {}
    # Not every delivery type that isn't "to the branch" is known, so the
    # rest is "other" rather than "door"
    delivery_type = _str(data.get("deliveryType"))
    origin = ", ".join(
        x
        for x in (_str(data.get("senderCityName")), _str(data.get("senderCountryName")))
        if x
    )
    destination = " ".join(
        x
        for x in (
            _str(data.get("recipientCityName")),
            _str(data.get("recipientPostCode")),
        )
        if x
    )
    return Parcel(
        id=parcel_id,
        number=number,
        owner_role=_str(item.get("ownerType")),
        current_status=_str(status.get("code")),
        status_name=_str(status.get("name")),
        category=_str(category.get("category")),
        destination_service=(
            "branch" if delivery_type in BRANCH_DELIVERY_TYPES else "other"
        ),
        branch=_branch(data),
        updated=_date(data.get("changeDate")),
        created=_date(data.get("createDate")),
        sender=_name(data.get("senderName")) or None,
        origin=origin or None,
        kind=_str(data.get("typeName")) or None,
        declared_value=_amount(data.get("declaredPrice")),
        to_pay=_amount(data.get("paySumTotalRecipient")),
        expected=_date(data.get("planDateDelivery")),
        recipient=_name(data.get("recipientName")) or None,
        destination=translit(destination, UkrainianKMU) if destination else None,
        redirect_to=_redirect_to(item),
    )


def parse_parcels(items: list[Any]) -> list[Parcel]:
    """Map shipments, dropping repeats of a parcel (pages can shift)."""
    parcels: dict[str, Parcel] = {}
    for item in items:
        parcel = parse_parcel(item)
        if parcel is not None:
            parcels.setdefault(parcel.key, parcel)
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
