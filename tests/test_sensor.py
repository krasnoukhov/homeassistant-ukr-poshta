"""Tests for the sensors and the coordinator behind them."""

from __future__ import annotations

from datetime import timedelta
import logging

import aiohttp
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import async_capture_events, async_fire_time_changed

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import (
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
)
from homeassistant.util import dt as dt_util

from custom_components.ukr_poshta.const import (
    CONF_ENGLISH,
    CONF_PICKUP_CODE,
    DOMAIN,
    EVENT_PARCEL_STATUS,
    UPDATE_INTERVAL,
)
from custom_components.ukr_poshta.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.ukr_poshta.sensor import device_name, object_id

from . import (
    ACCOUNT_ID,
    CLIENT_ID,
    IN_TRANSIT,
    IN_TRANSIT_SENSOR,
    KYIV_1,
    KYIV_LOCKER,
    KYIV_SENSOR,
    LAST_UPDATE_SENSOR,
    LOCKER_SENSOR,
    ODESA_5,
    ODESA_SENSOR,
    READY,
    TO_SEND_SENSOR,
    TOKEN,
    locker_message,
    make_token,
    notification,
    setup_entry,
    shipment,
)
from .conftest import FakeApi


async def _poll(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.tick(UPDATE_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


def _issue(hass: HomeAssistant, entry) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(DOMAIN, f"reauth_{entry.entry_id}")


async def test_ready_parcels_per_branch(hass: HomeAssistant, api: FakeApi) -> None:
    """The fixture account: Київ 1 has one ready, the other is in transit."""
    await setup_entry(hass)

    state = hass.states.get(KYIV_SENSOR)
    assert state.state == "1"
    assert state.attributes["parcels"] == ["AA000000002UA"]
    assert state.attributes["postcode"] == "01001"
    assert state.attributes["address"] == "вул. Хрещатик, 1"
    assert state.attributes["friendly_name"] == (
        "Ukrposhta Dmytro Delivered parcels in Kyiv 01001"
    )
    [details] = state.attributes["details"]
    assert details["number"] == "AA000000002UA"
    assert details["status_code"] == "21700"
    assert details["sender"] == "Shop"

    entity = er.async_get(hass).async_get(KYIV_SENSOR)
    assert entity.unique_id == f"{ACCOUNT_ID}_1001"
    device = dr.async_get(hass).async_get(entity.device_id)
    assert device.identifiers == {(DOMAIN, ACCOUNT_ID)}
    assert device.name == "Ukrposhta Dmytro"
    assert sorted(hass.states.async_entity_ids("sensor")) == [
        KYIV_SENSOR,
        IN_TRANSIT_SENSOR,
        LAST_UPDATE_SENSOR,
        TO_SEND_SENSOR,
    ]


async def test_ready_in_a_locker(
    hass: HomeAssistant, api: FakeApi, freezer: FrozenDateTimeFactory
) -> None:
    """A locker has its own status; the live parcel had no deliveryType."""
    parcel = {"branch": KYIV_LOCKER, "delivery_type": None}
    api.items = [shipment(IN_TRANSIT, **parcel)]
    await setup_entry(hass)
    assert hass.states.get(LOCKER_SENSOR) is None

    api.items = [
        shipment(IN_TRANSIT, code="21761", category="arrivedToParcelLocker", **parcel)
    ]
    await _poll(hass, freezer)
    state = hass.states.get(LOCKER_SENSOR)
    assert state.state == "1"
    assert state.attributes["postcode"] == "01301"
    assert hass.states.get(IN_TRANSIT_SENSOR).state == "0"


async def test_pickup_code(
    hass: HomeAssistant, api: FakeApi, freezer: FrozenDateTimeFactory
) -> None:
    """Notifications are asked for only while a parcel waits, and may fail."""
    api.items = [IN_TRANSIT]
    await setup_entry(hass, options={CONF_PICKUP_CODE: True})
    assert api.notification_requests == []

    api.items = [shipment(barcode="AA1", code="21761", branch=KYIV_LOCKER)]
    await _poll(hass, freezer)
    [details] = hass.states.get(LOCKER_SENSOR).attributes["details"]
    assert details["pickup_code"] is None

    api.notifications = [
        notification("AA1", locker_message("AA1", "01301", "01.01.2027", "123456"))
    ]
    await _poll(hass, freezer)
    [details] = hass.states.get(LOCKER_SENSOR).attributes["details"]
    assert details["pickup_code"] == "123456"
    assert details["returns_on"] == "2027-01-01T00:00:00+02:00"

    for status, body in ((500, []), (401, []), (200, {"error": "x"})):
        api.notifications_status, api.notifications = status, body
        await _poll(hass, freezer)
        state = hass.states.get(LOCKER_SENSOR)
        assert state.state == "1"
        assert state.attributes["details"][0]["pickup_code"] == "123456"
    assert len(api.notification_requests) == 5


@pytest.mark.parametrize("shown", [False, True])
async def test_pickup_code_only_where_asked(
    hass: HomeAssistant, api: FakeApi, freezer: FrozenDateTimeFactory, shown: bool
) -> None:
    """Off by default; the event never has it, even if it's already known."""
    events = async_capture_events(hass, EVENT_PARCEL_STATUS)
    api.items = [IN_TRANSIT]
    await setup_entry(hass, options={CONF_PICKUP_CODE: True} if shown else None)

    api.items = [shipment(barcode="AA1", code="21761", branch=KYIV_LOCKER)]
    api.notifications = [
        notification("AA1", locker_message("AA1", "01301", "01.01.2027", "123456"))
    ]
    await _poll(hass, freezer)
    [details] = hass.states.get(LOCKER_SENSOR).attributes["details"]
    assert details["returns_on"] == "2027-01-01T00:00:00+02:00"
    assert details.get("pickup_code") == ("123456" if shown else None)
    assert ("pickup_code" in details) is shown
    [event] = events
    assert event.data["number"] == "AA1"
    assert "pickup_code" not in event.data


async def test_in_transit_branch_gets_no_sensor(
    hass: HomeAssistant, api: FakeApi
) -> None:
    api.items = [shipment(IN_TRANSIT, branch=ODESA_5)]
    await setup_entry(hass)
    assert hass.states.get(ODESA_SENSOR) is None
    assert hass.states.get(IN_TRANSIT_SENSOR).state == "1"


async def test_in_transit(
    hass: HomeAssistant, api: FakeApi, freezer: FrozenDateTimeFactory
) -> None:
    entry = await setup_entry(hass)

    state = hass.states.get(IN_TRANSIT_SENSOR)
    assert state.state == "1"
    assert state.attributes["parcels"] == ["AA000000001UA"]
    assert state.attributes["details"][0]["status_code"] == "60501"
    assert state.attributes["friendly_name"] == (
        "Ukrposhta Dmytro Incoming parcels in transit"
    )
    assert state.attributes["icon"] == "mdi:truck-delivery"
    unique_id = er.async_get(hass).async_get(IN_TRANSIT_SENSOR).unique_id
    assert unique_id == f"{ACCOUNT_ID}_incoming_parcels_in_transit"

    # Sent ones and those that arrived don't count; door delivery does
    api.items = [
        shipment(IN_TRANSIT, barcode="AA1", owner="sender"),
        shipment(IN_TRANSIT, barcode="AA2", category="arrivedToOffice"),
        shipment(IN_TRANSIT, barcode="AA3", delivery_type="2", no_branch=True),
    ]
    await _poll(hass, freezer)
    assert hass.states.get(IN_TRANSIT_SENSOR).attributes["parcels"] == ["AA3"]

    # 0, not unavailable, once there are none
    api.items = [READY]
    await _poll(hass, freezer)
    assert hass.states.get(IN_TRANSIT_SENSOR).state == "0"

    # With branches picked, only parcels going to them count
    api.items = [
        shipment(IN_TRANSIT, barcode="AA1", branch=KYIV_1),
        shipment(IN_TRANSIT, barcode="AA2", branch=ODESA_5),
        shipment(IN_TRANSIT, barcode="AA3", no_branch=True),
    ]
    hass.config_entries.async_update_entry(entry, options={"branches": ["1001"]})
    await hass.async_block_till_done()
    assert hass.states.get(IN_TRANSIT_SENSOR).attributes["parcels"] == ["AA1"]


async def test_last_update(
    hass: HomeAssistant, api: FakeApi, freezer: FrozenDateTimeFactory
) -> None:
    await setup_entry(hass)
    answered = dt_util.utcnow()
    state = hass.states.get(LAST_UPDATE_SENSOR)
    assert dt_util.parse_datetime(state.state) == answered.replace(microsecond=0)
    assert state.attributes["device_class"] == "timestamp"
    entity = er.async_get(hass).async_get(LAST_UPDATE_SENSOR)
    assert entity.entity_category is EntityCategory.DIAGNOSTIC
    assert entity.unique_id == f"{ACCOUNT_ID}_last_update"

    # Through an outage it keeps the time of the last answer, past a day too
    api.status = 503
    await _poll(hass, freezer)
    freezer.tick(timedelta(days=2))
    await _poll(hass, freezer)
    assert hass.states.get(KYIV_SENSOR).state == STATE_UNAVAILABLE
    assert hass.states.get(IN_TRANSIT_SENSOR).state == STATE_UNAVAILABLE
    state = hass.states.get(LAST_UPDATE_SENSOR)
    assert dt_util.parse_datetime(state.state) == answered.replace(microsecond=0)

    # And on a rejected token
    api.status = 401
    await _poll(hass, freezer)
    assert hass.states.get(LAST_UPDATE_SENSOR).state != STATE_UNAVAILABLE


async def test_counts_follow_parcels(
    hass: HomeAssistant, api: FakeApi, freezer: FrozenDateTimeFactory
) -> None:
    await setup_entry(hass)

    # Another arrives at Київ 1, the first at Одеса 5
    api.items += [shipment(barcode="AA3"), shipment(barcode="AA4", branch=ODESA_5)]
    await _poll(hass, freezer)
    assert hass.states.get(KYIV_SENSOR).state == "2"
    assert hass.states.get(ODESA_SENSOR).state == "1"

    # All picked up: the sensors stay, at 0
    api.items = [IN_TRANSIT]
    await _poll(hass, freezer)
    assert hass.states.get(KYIV_SENSOR).state == "0"
    assert hass.states.get(ODESA_SENSOR).state == "0"
    assert er.async_get(hass).async_get(KYIV_SENSOR) is not None

    api.items = [READY]
    await _poll(hass, freezer)
    assert hass.states.get(KYIV_SENSOR).state == "1"


async def test_restart_keeps_sensors(
    hass: HomeAssistant, api: FakeApi, freezer: FrozenDateTimeFactory
) -> None:
    """A sensor comes back after a restart while its branch has nothing ready."""
    entry = await setup_entry(hass)
    api.items = [IN_TRANSIT]
    await _poll(hass, freezer)
    await hass.async_block_till_done()  # branch store written

    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    state = hass.states.get(KYIV_SENSOR)
    assert state.state == "0"
    assert "restored" not in state.attributes
    assert (
        len(er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)) == 4
    )

    api.items = [READY]
    await _poll(hass, freezer)
    assert hass.states.get(KYIV_SENSOR).state == "1"


@pytest.mark.parametrize(
    ("status", "exc"),
    [
        (403, None),
        (429, None),
        (500, None),
        (503, None),
        (200, aiohttp.ClientConnectionError()),
        (200, TimeoutError()),
    ],
)
async def test_outage_keeps_last_parcels(
    hass: HomeAssistant, api: FakeApi, freezer: FrozenDateTimeFactory, status, exc
) -> None:
    entry = await setup_entry(hass)
    api.status, api.exc = status, exc

    await _poll(hass, freezer)
    await _poll(hass, freezer)
    assert hass.states.get(KYIV_SENSOR).state == "1"
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert _issue(hass, entry) is None
    assert len(api.requests) == 4  # 2 to set up (data, empty page), still polling

    # Unavailable once the parcels are a day old
    freezer.tick(timedelta(days=1) - 2 * UPDATE_INTERVAL)
    await _poll(hass, freezer)
    assert hass.states.get(KYIV_SENSOR).state == STATE_UNAVAILABLE

    api.status, api.exc = 200, None
    await _poll(hass, freezer)
    assert hass.states.get(KYIV_SENSOR).state == "1"


async def test_401_starts_one_reauth(
    hass: HomeAssistant, api: FakeApi, freezer: FrozenDateTimeFactory
) -> None:
    entry = await setup_entry(hass)
    api.status = 401

    await _poll(hass, freezer)
    assert hass.states.get(KYIV_SENSOR).state == STATE_UNAVAILABLE
    [flow] = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert flow["context"]["source"] == "reauth"
    issue = _issue(hass, entry)
    assert issue.translation_key == "reauth_required"
    assert issue.translation_placeholders == {
        "name": "Dmytro",
        "login_url": "https://my.ukrposhta.ua/login",
    }

    # No retry loop: nothing more is sent until the token is replaced
    requests = len(api.requests)
    for _ in range(4):
        await _poll(hass, freezer)
    assert len(api.requests) == requests
    assert len(hass.config_entries.flow.async_progress_by_handler(DOMAIN)) == 1


async def test_expired_token_at_setup(hass: HomeAssistant, api: FakeApi) -> None:
    entry = await setup_entry(hass, token=make_token(expires_in=timedelta(seconds=-1)))
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert api.requests == []
    assert _issue(hass, entry) is not None
    assert hass.config_entries.flow.async_progress_by_handler(DOMAIN)


async def test_token_expires_while_running(
    hass: HomeAssistant, api: FakeApi, freezer: FrozenDateTimeFactory
) -> None:
    entry = await setup_entry(hass, token=make_token(expires_in=timedelta(minutes=20)))
    await _poll(hass, freezer)
    await _poll(hass, freezer)
    assert len(api.requests) == 4  # 2 per poll; the second poll sent nothing
    assert _issue(hass, entry) is not None


async def test_unavailable_api_retries_setup(hass: HomeAssistant, api: FakeApi) -> None:
    api.exc = aiohttp.ClientConnectionError()
    entry = await setup_entry(hass)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert _issue(hass, entry) is None


async def test_branch_filter(
    hass: HomeAssistant, api: FakeApi, freezer: FrozenDateTimeFactory
) -> None:
    """A filtered-out sensor stays, unavailable; new ones aren't made."""
    entry = await setup_entry(hass)
    assert hass.states.get(KYIV_SENSOR).state == "1"

    hass.config_entries.async_update_entry(entry, options={"branches": ["7777"]})
    await hass.async_block_till_done()
    api.items.append(shipment(barcode="AA4", branch=ODESA_5))
    await _poll(hass, freezer)

    assert hass.states.get(KYIV_SENSOR).state == STATE_UNAVAILABLE
    assert hass.states.get(ODESA_SENSOR) is None

    hass.config_entries.async_update_entry(entry, options={"branches": ["5005"]})
    await hass.async_block_till_done()
    assert hass.states.get(ODESA_SENSOR).state == "1"
    assert hass.states.get(KYIV_SENSOR).state == STATE_UNAVAILABLE


async def test_nothing_secret_logged(
    hass: HomeAssistant,
    api: FakeApi,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    entry = await setup_entry(hass)
    for status in (500, 403, 200, 401):
        api.status = status
        await _poll(hass, freezer)

    assert "Authentication failed" in caplog.text
    for secret in (TOKEN, CLIENT_ID, ACCOUNT_ID, "AA000000002UA", "Хрещатик"):
        assert secret not in caplog.text

    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["last_http_status"] == 401
    assert diagnostics["records"] == 2
    assert diagnostics["parcels"] == 2
    assert diagnostics["ready"] == 1
    for secret in (TOKEN, CLIENT_ID, ACCOUNT_ID, "AA000000002UA"):
        assert secret not in str(diagnostics)


@pytest.mark.parametrize(
    ("title", "name"),
    [
        ("Dmytro", "Ukrposhta Dmytro"),
        ("Ukrposhta", "Ukrposhta"),
        ("Укрпошта Мама", "Укрпошта Мама"),
        ("Dmytro's ukrposhta", "Dmytro's ukrposhta"),
    ],
)
def test_device_name(title: str, name: str) -> None:
    assert device_name(title) == name


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Dmytro", "ukr_poshta_dmytro_last_update"),
        ("Ukrposhta", "ukr_poshta_last_update"),
        ("Укрпошта Мама", "ukr_poshta_mama_last_update"),
        ("Dmytro's ukrposhta", "ukr_poshta_dmytro_s_last_update"),
    ],
)
def test_object_id(title: str, expected: str) -> None:
    assert object_id(title, "Last update") == expected


async def test_to_send(hass: HomeAssistant, api: FakeApi) -> None:
    """A draft made in the account: counted to send, no branch, not incoming."""
    draft = shipment(
        barcode="0500000000001", owner="sender", category="created", no_branch=True
    )
    draft["shipment_data"]["planDateDelivery"] = "2026-12-21 12:10:00"
    api.items.append(draft)
    await setup_entry(hass)

    state = hass.states.get(TO_SEND_SENSOR)
    assert state.state == "1"
    assert state.attributes["parcels"] == ["0500000000001"]
    assert state.attributes["next_expected"] == "2026-12-21T12:10:00+00:00"
    assert state.attributes["icon"] == "mdi:package-variant-closed"
    assert hass.states.get(IN_TRANSIT_SENSOR).state == "1"


async def test_english(hass: HomeAssistant, api: FakeApi) -> None:
    entry = await setup_entry(hass)
    hass.config_entries.async_update_entry(entry, options={CONF_ENGLISH: True})
    await hass.async_block_till_done()
    details = hass.states.get(KYIV_SENSOR).attributes["details"][0]
    assert details["status"] == "Arrived at the branch"
