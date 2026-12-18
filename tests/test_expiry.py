"""Tests for the warning before the token ends, and replacing the token."""

from __future__ import annotations

from datetime import timedelta

from freezegun.api import FrozenDateTimeFactory
from pytest_homeassistant.common import async_fire_time_changed

from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigEntryState,
)
from homeassistant.const import CONF_ACCESS_TOKEN, CONF_CLIENT_ID
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util

from custom_components.ukr_poshta.api import decode_token
from custom_components.ukr_poshta.const import DOMAIN

from . import CLIENT_ID, make_token, setup_entry
from .conftest import FakeApi


def _issue(
    hass: HomeAssistant, entry: ConfigEntry, kind: str = "token_expiring"
) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(DOMAIN, f"{kind}_{entry.entry_id}")


async def _poll_after(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, delta: timedelta
) -> None:
    freezer.tick(delta)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def _reconfigure(hass: HomeAssistant, entry: ConfigEntry, token: str) -> dict:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id}
    )
    assert result["step_id"] == "reconfigure"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ACCESS_TOKEN: token, CONF_CLIENT_ID: CLIENT_ID}
    )
    await hass.async_block_till_done()
    return result


async def test_no_warning_while_far_off(hass: HomeAssistant, api: FakeApi) -> None:
    entry = await setup_entry(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert _issue(hass, entry) is None


async def test_warns_two_weeks_ahead(hass: HomeAssistant, api: FakeApi) -> None:
    """The token still works; the repair says when it ends."""
    token = make_token(expires_in=timedelta(days=10))
    entry = await setup_entry(hass, token=token)

    assert entry.state is ConfigEntryState.LOADED
    issue = _issue(hass, entry)
    assert issue.severity is ir.IssueSeverity.WARNING
    assert issue.translation_placeholders["name"] == "Dmytro"
    assert issue.translation_placeholders["date"] == (
        dt_util.as_local(decode_token(token).expires).date().isoformat()
    )
    assert _issue(hass, entry, "reauth") is None


async def test_warning_comes_on_its_own(
    hass: HomeAssistant, api: FakeApi, freezer: FrozenDateTimeFactory
) -> None:
    """A token crossing the two-week mark gets the warning on the next poll."""
    entry = await setup_entry(hass, token=make_token(expires_in=timedelta(days=15)))
    assert _issue(hass, entry) is None

    await _poll_after(hass, freezer, timedelta(days=1, minutes=1))
    assert _issue(hass, entry) is not None


async def test_ended_token_leaves_only_reauth(
    hass: HomeAssistant, api: FakeApi, freezer: FrozenDateTimeFactory
) -> None:
    entry = await setup_entry(hass, token=make_token(expires_in=timedelta(days=1)))
    assert _issue(hass, entry) is not None

    await _poll_after(hass, freezer, timedelta(days=1, minutes=1))
    assert _issue(hass, entry) is None
    assert _issue(hass, entry, "reauth") is not None


async def test_new_token_clears_warning(hass: HomeAssistant, api: FakeApi) -> None:
    entry = await setup_entry(hass, token=make_token(expires_in=timedelta(days=10)))
    assert _issue(hass, entry) is not None

    new_token = make_token(expires_in=timedelta(days=365))
    result = await _reconfigure(hass, entry, new_token)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_ACCESS_TOKEN] == new_token
    assert entry.state is ConfigEntryState.LOADED
    assert _issue(hass, entry) is None


async def test_reconfigure_refuses_another_account(
    hass: HomeAssistant, api: FakeApi
) -> None:
    token = make_token()
    entry = await setup_entry(hass, token=token)

    result = await _reconfigure(hass, entry, make_token(account_id="200000000002"))

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_account"
    assert entry.data[CONF_ACCESS_TOKEN] == token


async def test_removed_entry_drops_warning(hass: HomeAssistant, api: FakeApi) -> None:
    entry = await setup_entry(hass, token=make_token(expires_in=timedelta(days=10)))
    assert _issue(hass, entry) is not None

    await hass.config_entries.async_remove(entry.entry_id)
    assert _issue(hass, entry) is None
