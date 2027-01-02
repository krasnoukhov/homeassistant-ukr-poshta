"""Tests for the redirect_parcel action."""

from __future__ import annotations

from typing import Any

import aiohttp
import pytest

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.ukr_poshta.api import ADDRESS_KEYS, redirect_body
from custom_components.ukr_poshta.const import DOMAIN

from . import CLIENT_ID, IN_TRANSIT, OFFICES, READY, add_entry, setup_entry
from .conftest import FakeApi

# Lockers are forbidden for the first, allowed for the second
TRANSIT_NUMBER = IN_TRANSIT["barcode"]
READY_NUMBER = READY["barcode"]
LOCKER, BRANCH = "01301", "65005"


async def redirect(
    hass: HomeAssistant, number: str, postcode: str, **extra: Any
) -> dict[str, Any] | None:
    return await hass.services.async_call(
        DOMAIN,
        "redirect_parcel",
        {"number": number, "postcode": postcode, **extra},
        blocking=True,
        return_response=True,
    )


def goes_to(hass: HomeAssistant, number: str) -> str | None:
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    parcel = next(p for p in entry.runtime_data.data if p.number == number)
    return parcel.branch.number if parcel.branch else None


def test_body_is_the_apps() -> None:
    """Every key the app sends, all null but the office's city, street and postcode."""
    body = redirect_body(CLIENT_ID, "AA000000002UA", OFFICES[LOCKER])
    address = body.pop("redirection_address")
    assert body == {
        "client_id": CLIENT_ID,
        "barcode": "AA000000002UA",
        "address_type": "post_office",
    }
    assert list(address) == list(ADDRESS_KEYS)
    assert len(address) == 34
    assert {k: v for k, v in address.items() if v is not None} == {
        "city": "Київ",
        "street": "вул. Хрещатик, 1",
        "postcode": LOCKER,
        "lift": False,
    }


async def test_redirects_to_locker(hass: HomeAssistant, api: FakeApi) -> None:
    await setup_entry(hass)
    response = await redirect(hass, READY_NUMBER, LOCKER)
    assert response == {
        "number": READY_NUMBER,
        "postcode": LOCKER,
        "office": "П-т Епіцентр (1234) Київ 01301",
        "office_type": "П-т",
        "result": "redirected",
        "reason": None,
    }
    assert api.redirects == [redirect_body(CLIENT_ID, READY_NUMBER, OFFICES[LOCKER])]
    assert goes_to(hass, READY_NUMBER) == LOCKER


async def test_redirects_to_branch(hass: HomeAssistant, api: FakeApi) -> None:
    await setup_entry(hass)
    response = await redirect(hass, TRANSIT_NUMBER, BRANCH)
    assert response["result"] == "redirected"
    assert response["office_type"] == OFFICES[BRANCH]["type"]
    assert goes_to(hass, TRANSIT_NUMBER) == BRANCH


async def test_locker_forbidden(hass: HomeAssistant, api: FakeApi) -> None:
    """Not even sent: Ukrposhta would answer 400 «Переадресація доступна тільки до відділення»."""
    await setup_entry(hass)
    response = await redirect(hass, TRANSIT_NUMBER, LOCKER)
    assert response["result"] == "locker_not_allowed"
    assert response["office_type"] == "П-т"
    assert api.redirects == []


async def test_rule_of_now(hass: HomeAssistant, api: FakeApi) -> None:
    """Lockers allowed since the last poll: the action reads the list again first."""
    await setup_entry(hass)
    api.items[0]["shipmentManagmentTest"]["redirection"][
        "ForbiddenDepartmentTypes"
    ] = []
    response = await redirect(hass, TRANSIT_NUMBER, LOCKER)
    assert response["result"] == "redirected"


async def test_refused(hass: HomeAssistant, api: FakeApi) -> None:
    await setup_entry(hass)
    api.redirect_status = 400
    api.redirect_answer = {
        "error": "Переадресація доступна тільки до відділення",
        "ErrorText": "Переадресація доступна тільки до відділення",
    }
    response = await redirect(hass, READY_NUMBER, LOCKER)
    assert response["result"] == "refused"
    assert response["reason"] == "Переадресація доступна тільки до відділення"
    assert goes_to(hass, READY_NUMBER) == "01001"


@pytest.mark.parametrize(
    ("status", "answer"),
    [(403, "<HTML>Access Denied</HTML>"), (502, [{"code": 50000}]), (500, "")],
)
async def test_failure_without_reason(
    hass: HomeAssistant, api: FakeApi, status: int, answer: Any
) -> None:
    await setup_entry(hass)
    api.redirect_status, api.redirect_answer = status, answer
    with pytest.raises(HomeAssistantError) as err:
        await redirect(hass, READY_NUMBER, LOCKER)
    assert err.value.translation_key == "request_failed"


async def test_cannot_connect(hass: HomeAssistant, api: FakeApi) -> None:
    await setup_entry(hass)
    api.office_exc = aiohttp.ClientError()
    with pytest.raises(HomeAssistantError) as err:
        await redirect(hass, READY_NUMBER, LOCKER)
    assert err.value.translation_key == "request_failed"
    assert api.redirects == []


async def test_accepted(hass: HomeAssistant, api: FakeApi) -> None:
    """2xx, but the list still shows the old branch."""
    await setup_entry(hass)
    api.move = False
    response = await redirect(hass, READY_NUMBER, LOCKER)
    assert response["result"] == "accepted"


async def test_already(hass: HomeAssistant, api: FakeApi) -> None:
    await setup_entry(hass)
    response = await redirect(hass, READY_NUMBER, "01001")
    assert response["result"] == "already"
    assert api.office_requests == []


async def test_only_once(hass: HomeAssistant, api: FakeApi) -> None:
    await setup_entry(hass)
    await redirect(hass, READY_NUMBER, LOCKER)
    response = await redirect(hass, READY_NUMBER, BRANCH)
    assert response["result"] == "not_allowed"
    assert len(api.redirects) == 1


@pytest.mark.parametrize(
    ("number", "postcode", "key"),
    [
        ("AA000000009UA", LOCKER, "parcel_not_found"),
        (READY_NUMBER, "1301", "invalid_postcode"),
        (READY_NUMBER, "013011", "invalid_postcode"),
        (READY_NUMBER, "99999", "no_office"),
    ],
)
async def test_bad_call(
    hass: HomeAssistant, api: FakeApi, number: str, postcode: str, key: str
) -> None:
    await setup_entry(hass)
    with pytest.raises(ServiceValidationError) as err:
        await redirect(hass, number, postcode)
    assert err.value.translation_key == key
    assert api.redirects == []


async def test_number_as_typed(hass: HomeAssistant, api: FakeApi) -> None:
    await setup_entry(hass)
    response = await redirect(hass, f" {READY_NUMBER.lower()} ", f" {LOCKER} ")
    assert response["result"] == "redirected"


async def test_refusal_raises_without_response(
    hass: HomeAssistant, api: FakeApi
) -> None:
    """A call that doesn't read the result still learns it failed."""
    await setup_entry(hass)
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(
            DOMAIN,
            "redirect_parcel",
            {"number": TRANSIT_NUMBER, "postcode": LOCKER},
            blocking=True,
        )
    assert err.value.translation_key == "locker_not_allowed"
    assert err.value.translation_placeholders["number"] == TRANSIT_NUMBER


async def test_success_without_response(hass: HomeAssistant, api: FakeApi) -> None:
    await setup_entry(hass)
    await hass.services.async_call(
        DOMAIN,
        "redirect_parcel",
        {"number": READY_NUMBER, "postcode": LOCKER},
        blocking=True,
    )
    assert goes_to(hass, READY_NUMBER) == LOCKER


async def test_entry_given(hass: HomeAssistant, api: FakeApi) -> None:
    entry = await setup_entry(hass)
    response = await redirect(
        hass, READY_NUMBER, LOCKER, config_entry_id=entry.entry_id
    )
    assert response["result"] == "redirected"
    with pytest.raises(ServiceValidationError) as err:
        await redirect(hass, READY_NUMBER, LOCKER, config_entry_id="nope")
    assert err.value.translation_key == "entry_not_found"


async def test_entry_not_loaded(hass: HomeAssistant, api: FakeApi) -> None:
    await setup_entry(hass)
    other = add_entry(hass)
    with pytest.raises(ServiceValidationError) as err:
        await redirect(hass, READY_NUMBER, LOCKER, config_entry_id=other.entry_id)
    assert err.value.translation_key == "entry_not_loaded"
