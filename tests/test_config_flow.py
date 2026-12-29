"""Tests for the Ukrposhta config, reauth and options flows."""

from __future__ import annotations

from datetime import timedelta

import aiohttp
import pytest

from homeassistant import config_entries
from homeassistant.const import CONF_ACCESS_TOKEN, CONF_CLIENT_ID, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir

from custom_components.ukr_poshta.const import (
    CONF_BRANCHES,
    CONF_ENGLISH,
    CONF_PICKUP_CODE,
    DOMAIN,
)

from . import (
    ACCOUNT_ID,
    CLIENT_ID,
    IN_TRANSIT,
    ODESA_5,
    TOKEN,
    add_entry,
    make_token,
    setup_entry,
    shipment,
)
from .conftest import FakeApi


async def _user_step(
    hass: HomeAssistant, token: str = TOKEN, client_id: str = CLIENT_ID
):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    return await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_NAME: "Dmytro", CONF_ACCESS_TOKEN: token, CONF_CLIENT_ID: client_id},
    )


async def test_setup(hass: HomeAssistant, api: FakeApi) -> None:
    """Values pasted as browser storage shows them, quotes included."""
    result = await _user_step(hass, f'"{TOKEN}"', f' "{CLIENT_ID}" ')

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Dmytro"
    assert result["data"] == {CONF_ACCESS_TOKEN: TOKEN, CONF_CLIENT_ID: CLIENT_ID}
    assert result["result"].unique_id == ACCOUNT_ID
    # English unless Home Assistant speaks Ukrainian
    assert result["result"].options == {CONF_ENGLISH: True}
    # Checked with one read-only request, then the entry's first refresh
    assert api.requests[0].query["skip"] == "0"
    await hass.async_block_till_done()
    assert (
        hass.states.get(
            "sensor.ukr_poshta_dmytro_delivered_parcels_in_kyiv_01001"
        ).state
        == "1"
    )


@pytest.mark.parametrize(
    ("token", "error"),
    [
        ("nope", "invalid_token"),
        (make_token(account_id=None), "invalid_token"),
        (make_token(kind="Refresh"), "refresh_token"),
        (make_token(expires_in=timedelta(seconds=-1)), "token_expired"),
    ],
)
async def test_bad_token_never_sent(
    hass: HomeAssistant, api: FakeApi, token: str, error: str
) -> None:
    result = await _user_step(hass, token)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_ACCESS_TOKEN: error}
    assert api.requests == []


@pytest.mark.parametrize(
    ("status", "exc", "error"),
    [
        (401, None, "invalid_auth"),
        (500, None, "server_error"),
        (403, None, "api_error"),
        (429, None, "api_error"),
        (200, aiohttp.ClientConnectionError(), "cannot_connect"),
        (200, TimeoutError(), "cannot_connect"),
        (200, RuntimeError("boom"), "unknown"),
    ],
)
async def test_api_errors(
    hass: HomeAssistant, api: FakeApi, status: int, exc, error: str
) -> None:
    api.status = status
    api.exc = exc
    result = await _user_step(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}
    assert len(api.requests) == 1

    # Fixed on the next try
    api.status, api.exc = 200, None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_NAME: "Dmytro", CONF_ACCESS_TOKEN: TOKEN, CONF_CLIENT_ID: CLIENT_ID},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_empty_account(hass: HomeAssistant, api: FakeApi) -> None:
    api.items = []
    result = await _user_step(hass)
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_already_configured(hass: HomeAssistant, api: FakeApi) -> None:
    add_entry(hass)
    result = await _user_step(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_another_account(hass: HomeAssistant, api: FakeApi) -> None:
    add_entry(hass)
    result = await _user_step(hass, make_token(account_id="200000000002"))
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert len(hass.config_entries.async_entries(DOMAIN)) == 2


async def _reauth(hass: HomeAssistant, token: str) -> dict:
    expired = make_token(expires_in=timedelta(seconds=-1))
    entry = await setup_entry(hass, token=expired)
    assert entry.state is config_entries.ConfigEntryState.SETUP_ERROR
    [flow] = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert flow["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {CONF_ACCESS_TOKEN: token, CONF_CLIENT_ID: CLIENT_ID}
    )
    await hass.async_block_till_done()
    return result


async def test_reauth(hass: HomeAssistant, api: FakeApi) -> None:
    new_token = make_token(expires_in=timedelta(days=300))
    result = await _reauth(hass, new_token)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    [entry] = hass.config_entries.async_entries(DOMAIN)
    assert entry.data[CONF_ACCESS_TOKEN] == new_token
    assert entry.state is config_entries.ConfigEntryState.LOADED
    assert not ir.async_get(hass).async_get_issue(DOMAIN, f"reauth_{entry.entry_id}")


async def test_reauth_wrong_account(hass: HomeAssistant, api: FakeApi) -> None:
    result = await _reauth(hass, make_token(account_id="200000000002"))
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_account"
    [entry] = hass.config_entries.async_entries(DOMAIN)
    assert entry.state is config_entries.ConfigEntryState.SETUP_ERROR


async def test_reauth_rejected_token(hass: HomeAssistant, api: FakeApi) -> None:
    api.status = 401
    result = await _reauth(hass, make_token(expires_in=timedelta(days=300)))
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}


def _options(result) -> dict[str, str]:
    schema = result["data_schema"].schema
    [selector] = [value for key, value in schema.items() if key == CONF_BRANCHES]
    return {x["value"]: x["label"] for x in selector.config["options"]}


async def test_options(hass: HomeAssistant, api: FakeApi) -> None:
    """Branches of incoming parcels are offered, in transit too."""
    api.items.append(shipment(IN_TRANSIT, barcode="AA9", branch=ODESA_5))
    entry = await setup_entry(hass)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert _options(result) == {
        "1001": "Kyiv 01001 · вул. Хрещатик, 1",
        "5005": "Odesa 65005 · вул. Хрещатик, 1",
    }

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_BRANCHES: ["5005"]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {
        CONF_BRANCHES: ["5005"],
        CONF_ENGLISH: False,
        CONF_PICKUP_CODE: False,
    }


async def test_options_keep_unknown_pick(hass: HomeAssistant, api: FakeApi) -> None:
    entry = await setup_entry(hass, branches=["7777"])
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert _options(result)["7777"] == "7777"


async def test_options_not_loaded(hass: HomeAssistant, api: FakeApi) -> None:
    api.status = 500
    entry = await setup_entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_loaded"


async def test_new_entry_in_ukrainian(hass: HomeAssistant, api: FakeApi) -> None:
    hass.config.language = "uk"
    result = await _user_step(hass, TOKEN, CLIENT_ID)
    assert result["result"].options == {CONF_ENGLISH: False}
