"""Tests for mapping shipments to parcels."""

from __future__ import annotations

from datetime import UTC, datetime
import json

import pytest

from custom_components.ukr_poshta.parcels import (
    Branch,
    Parcel,
    add_pickup,
    incoming_branches,
    parse_parcel,
    parse_parcels,
    ready_by_branch,
)

from . import (
    IN_TRANSIT,
    KYIV_LOCKER,
    ODESA_5,
    READY,
    SHIPMENTS,
    locker_message,
    notification,
    shipment,
)


def test_fixture_maps() -> None:
    ready = parse_parcel(READY)
    assert ready is not None
    assert ready.id == "000000000000000000000002"
    assert ready.number == "AA000000002UA"
    assert ready.owner_role == "recipient"
    assert ready.current_status == "21700"
    assert ready.status_name == "Надходження до ВПЗ"
    assert ready.destination_service == "branch"
    assert ready.branch is not None
    assert ready.branch.id == "1001"
    assert ready.branch.number == "01001"
    assert ready.branch.name == "Київ 1"
    assert ready.branch.title == "Kyiv 01001"
    assert ready.branch.address == "вул. Хрещатик, 1"
    assert ready.category == "arrivedToOffice"
    assert ready.ready
    assert not ready.in_transit

    in_transit = parse_parcel(IN_TRANSIT)
    assert in_transit is not None
    assert in_transit.current_status == "60501"
    assert in_transit.category == "inTransit"
    assert in_transit.destination_service == "branch"  # deliveryType "1"
    assert not in_transit.ready
    assert in_transit.in_transit


def test_details() -> None:
    parcel = parse_parcel(READY)
    assert parcel is not None
    assert parcel.updated == datetime(2026, 1, 3, 8, 30, tzinfo=UTC)
    assert parcel.details() == {
        "number": "AA000000002UA",
        "status": "Надходження до ВПЗ",
        "status_code": "21700",
        "category": "arrivedToOffice",
        "updated": "2026-01-03T08:30:00+00:00",
        "created": "2025-12-20T09:00:00+00:00",
        "expected": "2026-01-01T00:00:00+00:00",
        "sender": "Shop",
        "recipient": "x",
        "from": "Shenzhen, Китай",
        "to": "Kyiv 01001",
        "postcode": "01001",
        "type": "Дрібний пакет",
        "declared_value": 250.5,
        "to_pay": 0.0,
        "redirect_to": ["branch", "locker"],
        "returns_on": None,
    }


def test_details_missing_fields() -> None:
    item = shipment(no_branch=True)
    data = item["shipment_data"]
    data.update(
        changeDate=None,
        createDate="soon",
        senderName=None,
        senderCityName="",
        declaredPrice=None,
        paySumTotalRecipient="n/a",
    )
    parcel = parse_parcel(item)
    assert parcel is not None
    details = parcel.details()
    assert details["updated"] is None
    assert details["created"] is None
    assert details["sender"] is None
    assert details["from"] == "Китай"
    # No branch yet: the city and postcode
    assert details["to"] == "x 01001"
    assert details["postcode"] is None
    assert details["declared_value"] is None
    assert details["to_pay"] is None


def test_storage_round_trip() -> None:
    parcels = parse_parcels([*SHIPMENTS, shipment(barcode="AA1", no_branch=True)])
    stored = json.loads(json.dumps([p.as_dict() for p in parcels]))
    assert [Parcel.from_dict(x) for x in stored] == parcels


def test_in_transit_only_incoming() -> None:
    sent = parse_parcel(shipment(IN_TRANSIT, owner="sender"))
    assert sent is not None and not sent.in_transit
    door = parse_parcel(shipment(IN_TRANSIT, delivery_type="2", no_branch=True))
    assert door is not None and door.in_transit


def test_only_ready_count() -> None:
    """The fixture account: one in transit, one at Київ 1."""
    ready = ready_by_branch(parse_parcels(SHIPMENTS))
    assert {k: [p.number for p in v] for k, v in ready.items()} == {
        "1001": ["AA000000002UA"]
    }


def test_not_ready() -> None:
    items = [
        shipment(barcode="AA1", owner="sender"),
        shipment(barcode="AA2", code="60501"),
        shipment(barcode="AA3", code="41000"),
        shipment(barcode="AA4", delivery_type="2"),
        shipment(barcode="AA5", no_branch=True),
        shipment(barcode="AA6", deleted=True),
    ]
    assert ready_by_branch(parse_parcels(items)) == {}


def test_branch_delivery_types() -> None:
    items = [
        shipment(barcode="AA1", delivery_type=None),
        shipment(barcode="AA2", delivery_type="1"),
        shipment(barcode="AA3", delivery_type=""),
    ]
    assert len(ready_by_branch(parse_parcels(items))["1001"]) == 3


def test_branch_id_falls_back_to_id() -> None:
    item = shipment()
    item["shipment_data"]["recip_exec_subdiv"]["ext_id"] = None
    parcel = parse_parcel(item)
    assert parcel is not None and parcel.branch is not None
    assert parcel.branch.id == "10001"


def test_duplicates_dropped() -> None:
    parcels = parse_parcels([READY, READY, shipment(barcode="AA9")])
    assert [p.number for p in parcels] == ["AA000000002UA", "AA9"]


def test_same_barcode_both_roles_kept() -> None:
    """Sent to yourself: one record per role; only the incoming one counts."""
    parcels = parse_parcels([READY, shipment(owner="sender")])
    assert len(parcels) == 2
    assert len(ready_by_branch(parcels)["1001"]) == 1


def test_grouped_by_branch() -> None:
    items = [
        shipment(barcode="AA1"),
        shipment(barcode="AA2", branch=ODESA_5),
        shipment(barcode="AA3", branch=ODESA_5),
    ]
    ready = ready_by_branch(parse_parcels(items))
    assert {k: len(v) for k, v in ready.items()} == {"1001": 1, "5005": 2}


def test_incoming_branches() -> None:
    items = [
        shipment(IN_TRANSIT, branch=ODESA_5),
        shipment(barcode="AA1", owner="sender"),
        shipment(barcode="AA2", delivery_type="2"),
    ]
    assert list(incoming_branches(parse_parcels(items))) == ["5005"]


def test_junk_skipped() -> None:
    assert parse_parcel(None) is None
    assert parse_parcel({"barcode": "AA1"}) is None
    assert parse_parcel({"shipment_data": {}}) is None


@pytest.mark.parametrize(
    ("name", "postcode", "title"),
    [
        ("Івано-Франківськ 26", "76026", "Ivano-Frankivsk 76026"),
        ("Київ 150", "03150", "Kyiv 03150"),
        ("Крихівці", "76495", "Krykhivtsi 76495"),
        # A number that isn't the postcode's stays
        ("Поштомат 123456", "76026", "Poshtomat 123456 76026"),
        ("Київ 1", None, "Kyiv 1"),
    ],
)
def test_branch_title(name: str, postcode: str | None, title: str) -> None:
    assert Branch("1", postcode, name, None).title == title


def test_details_in_english() -> None:
    """By status group; a group without English keeps Ukrposhta's name."""
    details = parse_parcel(READY).details(english=True)
    assert details["status"] == "Arrived at the branch"
    assert details["from"] == "Shenzhen, Kytai"
    locker = parse_parcel(shipment(category="arrivedToParcelLocker"))
    assert locker.details(english=True)["status"] == "Arrived at the parcel locker"
    unknown = parse_parcel(shipment(category="somethingNew")).details(english=True)
    assert unknown["status"] == "Надходження до ВПЗ"


def test_to_send() -> None:
    """A draft made in the account, as Ukrposhta lists it."""
    item = shipment(owner="sender", category="created", no_branch=True)
    item["isDraft"] = True
    data = item["shipment_data"]
    data["exec_status"] = {"id": None, "code": None, "name": "Створене"}
    data.update(
        planDateDelivery="2026-12-21 12:10:00",
        recipientCityName="Київ",
        recipientName="Shevchenko Taras -",
    )
    parcel = parse_parcel(item)
    assert parcel.to_send
    assert parcel.recipient == "Shevchenko Taras"  # "-" = no patronymic
    assert not parcel.in_transit
    details = parcel.details()
    assert details["status_code"] == ""
    assert details["to"] == "Kyiv 01001"
    assert details["expected"] == "2026-12-21T12:10:00+00:00"


def test_restores_older_snapshot() -> None:
    data = parse_parcel(READY).as_dict()
    for key in ("expected", "recipient", "destination", "redirect_to"):
        del data[key]
    data["gone"] = 1
    restored = Parcel.from_dict(data)
    assert restored.ready
    assert restored.redirect_to == ()


def _redirection(item: dict, **rule: object) -> dict:
    item["shipmentManagmentTest"]["redirection"].update(rule)
    return item


@pytest.mark.parametrize(
    ("rule", "expected"),
    [
        ({}, ("branch",)),  # the fixture: lockers forbidden
        ({"ForbiddenDepartmentTypes": []}, ("branch", "locker")),
        ({"ForbiddenDepartmentTypes": None}, ("branch", "locker")),
        ({"AllowAddress": True}, ("branch", "address")),
        ({"AllowPostoffice": False}, ()),
        ({"IsAllowed": False}, ()),
        ({"IsAllowed": None}, ()),
    ],
)
def test_redirect_to(rule: dict, expected: tuple[str, ...]) -> None:
    parcel = parse_parcel(_redirection(shipment(IN_TRANSIT), **rule))
    assert parcel.redirect_to == expected
    assert parcel.details()["redirect_to"] == list(expected)


@pytest.mark.parametrize("checks", [None, {}, {"redirection": None}, "x"])
def test_redirect_to_missing(checks: object) -> None:
    item = shipment(IN_TRANSIT)
    item["shipmentManagmentTest"] = checks
    assert parse_parcel(item).redirect_to == ()


LOCKER = shipment(barcode="AA1", code="21761", branch=KYIV_LOCKER)


def _with_pickup(items: list, notifications: list, last: list | None = None) -> list:
    return add_pickup(parse_parcels(items), notifications, last or [])


def test_pickup_code() -> None:
    """The latest notification naming the parcel and its locker counts."""
    notifications = [
        None,
        {"content": {"message": "Код 111111", "data": None}},
        notification("AA1", "Відправлення AA1 переадресовано до відділення 01301"),
        notification("AA2", locker_message("AA2", "01301", "02.01.2027", "222222")),
        notification("AA1", locker_message("AA1", "01301", "01.01.2027", "123456")),
        notification("AA1", locker_message("AA1", "01301", "31.12.2026", "333333")),
    ]
    [parcel] = _with_pickup([LOCKER], notifications)
    details = parcel.details(pickup_code=True)
    assert details["pickup_code"] == "123456"
    assert details["returns_on"] == "2027-01-01T00:00:00+02:00"
    assert "123456" not in str(parcel.details())
    stored = json.loads(json.dumps(parcel.as_dict()))
    assert Parcel.from_dict(stored) == parcel

    # Kept while the notification is missing, not once it's picked up
    [kept] = _with_pickup([LOCKER], [], [parcel])
    assert kept.pickup_code == "123456" and kept.returns_on == parcel.returns_on
    picked_up = shipment(LOCKER, code="41000")
    [gone] = _with_pickup([picked_up], notifications, [parcel])
    assert gone.pickup_code is None and gone.returns_on is None


def test_pickup_code_of_another_locker() -> None:
    """A redirected parcel doesn't show the previous locker's code."""
    old = notification("AA1", locker_message("AA1", "01301", "01.01.2027", "123456"))
    [before] = _with_pickup([LOCKER], [old])
    [parcel] = _with_pickup([shipment(LOCKER, branch=ODESA_5)], [old], [before])
    assert parcel.pickup_code is None and parcel.returns_on is None


def test_return_date_at_a_branch() -> None:
    message = (
        "Відправлення AA1 —з 13.12.2026 у відділенні 01001, Київ, вул. Хрещатик, 1. "
        "Дата повернення 12.01.2027. Отримайте поза чергою"
    )
    [parcel] = _with_pickup([shipment(barcode="AA1")], [notification("AA1", message)])
    assert parcel.pickup_code is None
    assert parcel.details()["returns_on"] == "2027-01-12T00:00:00+02:00"
