"""The redirect_parcel action."""

from __future__ import annotations

import re
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_CONFIG_ENTRY_ID
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .api import AuthFailed, RedirectRefused, UkrposhtaError
from .const import DOMAIN, LOCKER_OFFICE_TYPE
from .coordinator import UkrposhtaCoordinator
from .parcels import Parcel

SERVICE_REDIRECT_PARCEL = "redirect_parcel"
ATTR_NUMBER = "number"
ATTR_POSTCODE = "postcode"

POSTCODE = re.compile(r"\d{5}")
# Results after which the parcel goes (or went) where it was asked to
DONE = frozenset({"redirected", "accepted", "already"})

SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_NUMBER): vol.All(cv.string, vol.Strip, vol.Upper),
        vol.Required(ATTR_POSTCODE): vol.All(cv.string, vol.Strip),
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
    }
)


def _error(key: str, **placeholders: str) -> ServiceValidationError:
    return ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=placeholders,
    )


def _coordinators(
    hass: HomeAssistant, entry_id: str | None
) -> list[UkrposhtaCoordinator]:
    if entry_id is None:
        entries = hass.config_entries.async_loaded_entries(DOMAIN)
    else:
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain != DOMAIN:
            raise _error("entry_not_found")
        if entry.state is not ConfigEntryState.LOADED:
            raise _error("entry_not_loaded", name=entry.title)
        entries = [entry]
    return [entry.runtime_data for entry in entries]


def _incoming(coordinator: UkrposhtaCoordinator, number: str) -> Parcel | None:
    return next(
        (
            parcel
            for parcel in coordinator.data or []
            if parcel.owner_role == "recipient" and parcel.number == number
        ),
        None,
    )


async def _async_redirect(call: ServiceCall) -> ServiceResponse:
    number: str = call.data[ATTR_NUMBER]
    postcode: str = call.data[ATTR_POSTCODE]
    if not POSTCODE.fullmatch(postcode):
        raise _error("invalid_postcode", postcode=postcode)

    found: tuple[UkrposhtaCoordinator, Parcel] | None = None
    for coordinator in _coordinators(call.hass, call.data.get(ATTR_CONFIG_ENTRY_ID)):
        # Ukrposhta's rule of now, not of the last poll
        await coordinator.async_refresh()
        if parcel := _incoming(coordinator, number):
            found = coordinator, parcel
            break
    if found is None:
        raise _error("parcel_not_found", number=number)
    coordinator, parcel = found

    response: dict[str, Any] = {
        "number": number,
        "postcode": postcode,
        "office": None,
        "office_type": None,
        "reason": None,
    }

    def result(value: str, reason: str | None = None) -> ServiceResponse:
        response.update(result=value, reason=reason)
        # A call that doesn't read the response still has to learn it failed
        if value not in DONE and not call.return_response:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key=value,
                translation_placeholders={
                    "number": number,
                    "postcode": postcode,
                    "reason": reason or "",
                },
            )
        return response

    if parcel.branch and parcel.branch.number == postcode:
        return result("already")
    if "branch" not in parcel.redirect_to:
        return result("not_allowed")

    client = coordinator.client
    try:
        office = await client.async_get_office(postcode)
        if office is None:
            raise _error("no_office", postcode=postcode)
        response["office"] = office.get("name_short") or office.get("name")
        response["office_type"] = office.get("type")
        if (
            office.get("type") == LOCKER_OFFICE_TYPE
            and "locker" not in parcel.redirect_to
        ):
            return result("locker_not_allowed")
        await client.async_redirect(number, office)
    except RedirectRefused as err:
        return result("refused", err.reason)
    except AuthFailed as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="auth_failed"
        ) from err
    except UkrposhtaError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="request_failed",
            translation_placeholders={"error": f"{type(err).__name__}: {err}"},
        ) from err

    await coordinator.async_refresh()
    parcel = _incoming(coordinator, number)
    moved = parcel is not None and parcel.branch and parcel.branch.number == postcode
    return result("redirected" if moved else "accepted")


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    hass.services.async_register(
        DOMAIN,
        SERVICE_REDIRECT_PARCEL,
        _async_redirect,
        schema=SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
