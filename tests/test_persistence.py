"""Tests for what the coordinator keeps across restarts, and status events."""

from __future__ import annotations

from datetime import timedelta
import json
import logging
from typing import Any

import aiohttp
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import async_capture_events, async_fire_time_changed

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.ukr_poshta.const import EVENT_PARCEL_STATUS, UPDATE_INTERVAL
from custom_components.ukr_poshta.coordinator import SAVE_DELAY, SAVE_INTERVAL

from . import (
    IN_TRANSIT,
    IN_TRANSIT_SENSOR,
    KYIV_SENSOR,
    LAST_UPDATE_SENSOR,
    READY,
    add_entry,
    setup_entry,
    shipment,
)
from .conftest import FakeApi


async def _poll(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.tick(UPDATE_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def _saved(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
    entry,
) -> dict[str, Any] | None:
    """The entry's file once a delayed write is done."""
    freezer.tick(SAVE_DELAY)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    stored = hass_storage.get(f"ukr_poshta.{entry.entry_id}")
    return stored["data"] if stored else None


async def test_snapshot(
    hass: HomeAssistant,
    api: FakeApi,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
) -> None:
    entry = await setup_entry(hass)
    answered = dt_util.utcnow()
    saved = await _saved(hass, freezer, hass_storage, entry)

    assert saved["answered"] == answered.isoformat()
    assert [p["number"] for p in saved["parcels"]] == ["AA000000001UA", "AA000000002UA"]
    assert saved["statuses"] == {
        "recipient:AA000000001UA": "60501",
        "recipient:AA000000002UA": "21700",
    }
    assert list(saved["branches"]) == ["1001"]
    # Parsed parcels only: no phones, recipients or raw fields
    text = json.dumps(saved, ensure_ascii=False)
    for raw in ("111111111111", "recipientName", "shipment_data", "clientTel"):
        assert raw not in text

    # Unchanged, it's rewritten only once in a while
    await _poll(hass, freezer)
    assert (await _saved(hass, freezer, hass_storage, entry))["answered"] == (
        answered.isoformat()
    )
    freezer.tick(SAVE_INTERVAL)
    await _poll(hass, freezer)
    saved = await _saved(hass, freezer, hass_storage, entry)
    assert saved["answered"] != answered.isoformat()

    # A change is written at once
    api.items = [READY]
    await _poll(hass, freezer)
    saved = await _saved(hass, freezer, hass_storage, entry)
    assert [p["number"] for p in saved["parcels"]] == ["AA000000002UA"]


@pytest.mark.parametrize("status", [503, 403])
async def test_restart_during_outage(
    hass: HomeAssistant,
    api: FakeApi,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    status: int,
) -> None:
    """The last parcels are shown until a day old, then Ukrposhta is back."""
    entry = await setup_entry(hass)
    answered = dt_util.utcnow()
    freezer.tick(timedelta(minutes=5))

    api.status = status
    caplog.set_level(logging.WARNING)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get(KYIV_SENSOR).state == "1"
    assert hass.states.get(KYIV_SENSOR).attributes["details"][0]["sender"] == "Shop"
    assert hass.states.get(IN_TRANSIT_SENSOR).state == "1"
    last_update = hass.states.get(LAST_UPDATE_SENSOR).state
    assert dt_util.parse_datetime(last_update) == answered.replace(microsecond=0)
    assert "showing the parcels as of" in caplog.text

    # The coordinator keeps polling
    requests = len(api.requests)
    await _poll(hass, freezer)
    assert len(api.requests) == requests + 1

    freezer.tick(timedelta(days=1))
    await _poll(hass, freezer)
    assert hass.states.get(KYIV_SENSOR).state == STATE_UNAVAILABLE
    assert hass.states.get(IN_TRANSIT_SENSOR).state == STATE_UNAVAILABLE

    api.status = 200
    await _poll(hass, freezer)
    assert hass.states.get(KYIV_SENSOR).state == "1"


async def test_outage_with_nothing_stored_retries(
    hass: HomeAssistant, api: FakeApi, hass_storage: dict[str, Any]
) -> None:
    """A 0.1.0 file has branches only: nothing to show, so setup is retried."""
    entry = add_entry(hass)
    hass_storage[f"ukr_poshta.{entry.entry_id}"] = {
        "version": 1,
        "key": f"ukr_poshta.{entry.entry_id}",
        "data": {"branches": {}},
    }
    api.exc = aiohttp.ClientConnectionError()
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_removed_entry_leaves_no_file(
    hass: HomeAssistant,
    api: FakeApi,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
) -> None:
    """A delayed write pending at removal doesn't bring the file back."""
    entry = await setup_entry(hass)
    api.items = [READY]
    await _poll(hass, freezer)  # a write is pending

    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert await _saved(hass, freezer, hass_storage, entry) is None


async def test_status_events(
    hass: HomeAssistant, api: FakeApi, freezer: FrozenDateTimeFactory
) -> None:
    events = async_capture_events(hass, EVENT_PARCEL_STATUS)
    entry = await setup_entry(hass)
    assert events == []  # nothing to compare the first answer with

    # The one in transit arrives; a new one is sent
    api.items = [
        shipment(IN_TRANSIT, code="21700", category="arrivedToOffice"),
        READY,
        shipment(barcode="AA9", owner="sender", code="41000"),
    ]
    await _poll(hass, freezer)
    arrived, sent = (event.data for event in events)
    assert arrived["entry_id"] == entry.entry_id
    assert arrived["direction"] == "incoming"
    assert arrived["previous_status_code"] == "60501"
    assert arrived["number"] == "AA000000001UA"
    assert arrived["status_code"] == "21700"
    assert arrived["to"] == "Kyiv 01001"
    assert sent["direction"] == "sent"
    assert sent["previous_status_code"] is None
    assert sent["number"] == "AA9"

    # Unchanged: nothing, also after a restart
    await _poll(hass, freezer)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert len(events) == 2

    # Statuses from before the restart count
    api.items = [shipment(code="41000")]
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    [*_, picked_up] = events
    assert len(events) == 3
    assert picked_up.data["number"] == "AA000000002UA"
    assert picked_up.data["previous_status_code"] == "21700"


async def test_no_events_after_upgrade(
    hass: HomeAssistant, api: FakeApi, hass_storage: dict[str, Any]
) -> None:
    """A 0.1.0 file has no statuses: the first answer fires nothing."""
    events = async_capture_events(hass, EVENT_PARCEL_STATUS)
    entry = add_entry(hass)
    hass_storage[f"ukr_poshta.{entry.entry_id}"] = {
        "version": 1,
        "key": f"ukr_poshta.{entry.entry_id}",
        "data": {
            "branches": {
                "1001": {
                    "id": "1001",
                    "number": "01001",
                    "name": "Київ 1",
                    "address": None,
                }
            }
        },
    }
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(KYIV_SENSOR).state == "1"
    assert events == []
