"""Tests for mapping shipments to parcels."""

from __future__ import annotations

from custom_components.ukrposhta.parcels import (
    incoming_branches,
    parse_parcel,
    parse_parcels,
    ready_by_branch,
)

from . import IN_TRANSIT, ODESA_5, READY, SHIPMENTS, shipment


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
    assert ready.branch.title == "Kyiv 1"
    assert ready.branch.address == "вул. Хрещатик, 1"
    assert ready.ready

    in_transit = parse_parcel(IN_TRANSIT)
    assert in_transit is not None
    assert in_transit.current_status == "60501"
    assert in_transit.destination_service == "branch"  # deliveryType "1"
    assert not in_transit.ready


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
