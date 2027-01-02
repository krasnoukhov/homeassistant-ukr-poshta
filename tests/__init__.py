"""Helpers for Ukrposhta tests.

fixtures/shipments.json is a real response with every value but statuses and
types replaced: AA000000001UA is in transit (60501), AA000000002UA waits at
Київ 1 (21700). Both go to Київ 1, from "Shop" in Shenzhen. Both can be
redirected to a branch; lockers and PUDO points are forbidden for the first.
"""

from __future__ import annotations

import base64
import copy
from datetime import timedelta
import json
from pathlib import Path
from typing import Any

from pytest_homeassistant.common import MockConfigEntry

from homeassistant.const import CONF_ACCESS_TOKEN, CONF_CLIENT_ID
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.ukr_poshta.const import CONF_BRANCHES, DOMAIN

ACCOUNT_ID = "100000000001"
CLIENT_ID = "00000000-0000-4000-8000-000000000001"

SHIPMENTS: list[dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "shipments.json").read_text()
)
IN_TRANSIT, READY = SHIPMENTS

KYIV_1 = {"ext_id": "1001", "name_short": "Київ 1", "postcode": "01001"}
ODESA_5 = {"ext_id": "5005", "name_short": "Одеса 5", "postcode": "65005"}
KYIV_LOCKER = {
    "ext_id": "1444000",
    "name_short": "П-т Епіцентр (1234) Київ 01301",
    "postcode": "01301",
}

# As get_postoffices lists them, the fields the redirect reads
OFFICES: dict[str, dict[str, Any]] = {
    "01301": {
        "postcode": "01301",
        "type": "П-т",
        "name_short": "П-т Епіцентр (1234) Київ 01301",
        "city_name": "Київ",
        "address": "вул. Хрещатик, 1",
        "mrz_nmbr": 1444000,
    },
    "65005": {
        "postcode": "65005",
        "type": "МВ",  # noqa: RUF001 - Ukrposhta's code for a city branch
        "name_short": "Одеса 5",
        "city_name": "Одеса",
        "address": "вул. Дерибасівська, 5",
        "mrz_nmbr": 5005,
    },
}

KYIV_SENSOR = "sensor.ukr_poshta_dmytro_delivered_parcels_in_kyiv_01001"
ODESA_SENSOR = "sensor.ukr_poshta_dmytro_delivered_parcels_in_odesa_65005"
LOCKER_SENSOR = (
    "sensor.ukr_poshta_dmytro_delivered_parcels_in_p_t_epitsentr_1234_kyiv_01301"
)
IN_TRANSIT_SENSOR = "sensor.ukr_poshta_dmytro_incoming_parcels_in_transit"
LAST_UPDATE_SENSOR = "sensor.ukr_poshta_dmytro_last_update"
TO_SEND_SENSOR = "sensor.ukr_poshta_dmytro_parcels_to_send"


def _b64(data: dict[str, Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()


def make_token(
    account_id: str | None = ACCOUNT_ID,
    expires_in: timedelta = timedelta(days=365),
    kind: str = "Access",
) -> str:
    """An unsigned JWT shaped like A_JWT."""
    payload: dict[str, Any] = {
        "exp": int((dt_util.utcnow() + expires_in).timestamp()),
        "type": kind,
        "role": ["CLIENT"],
    }
    if account_id is not None:
        payload["account_id"] = account_id
    return f"{_b64({'alg': 'HS256', 'typ': 'JWT'})}.{_b64(payload)}.c2lnbmF0dXJl"


TOKEN = make_token()


def shipment(
    base: dict[str, Any] = READY,
    *,
    barcode: str | None = None,
    code: str | None = None,
    category: str | None = None,
    owner: str | None = None,
    delivery_type: Any = ...,
    branch: dict[str, str] | None = None,
    no_branch: bool = False,
    deleted: bool = False,
) -> dict[str, Any]:
    """A copy of a fixture shipment with some fields changed."""
    item = copy.deepcopy(base)
    data = item["shipment_data"]
    if barcode is not None:
        item["barcode"] = data["barcode"] = barcode
        item["_id"]["$oid"] = barcode.lower().rjust(24, "0")
    if code is not None:
        data["exec_status"]["code"] = code
    if category is not None:
        data["status"]["category"] = category
    if owner is not None:
        item["ownerType"] = owner
    if delivery_type is not ...:
        data["deliveryType"] = delivery_type
    if branch is not None:
        data["recipientPostCode"] = branch["postcode"]
        data["recip_exec_subdiv"].update(
            ext_id=branch["ext_id"],
            id=f"9{branch['ext_id']}",
            name_short=branch["name_short"],
            name=f"Відділення {branch['name_short']}",
        )
    if no_branch:
        data["recip_exec_subdiv"] = None
    if deleted:
        item["isDelete"] = True
    return item


def notification(number: str, message: str) -> dict[str, Any]:
    """One of the app's notifications, without the fields nothing reads."""
    return {
        "content": {"title": "x", "message": message, "data": {"shki": number}},
        "readStatus": False,
        "type": "parcelInfo",
    }


def locker_message(number: str, postcode: str, until: str, code: str) -> str:
    """As Ukrposhta writes it, its double space too."""
    return (
        f"Отримайте {number} у поштоматі  {postcode}, Київ, вул. Хрещатик, 1, ЖК. "
        f"Зберігання до {until}. Код {code}"
    )


def add_entry(
    hass: HomeAssistant,
    token: str = TOKEN,
    branches: list[str] | None = None,
    options: dict[str, Any] | None = None,
) -> MockConfigEntry:
    """Add a Dmytro entry, tracking the given branches or all of them."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Dmytro",
        unique_id=ACCOUNT_ID,
        data={CONF_ACCESS_TOKEN: token, CONF_CLIENT_ID: CLIENT_ID},
        options={
            **({} if branches is None else {CONF_BRANCHES: branches}),
            **(options or {}),
        },
    )
    entry.add_to_hass(hass)
    return entry


async def set_options(
    hass: HomeAssistant, entry: MockConfigEntry, options: dict[str, Any]
) -> None:
    """Save options as a user would."""
    result = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(result["flow_id"], options)
    await hass.async_block_till_done()


async def setup_entry(hass: HomeAssistant, **kwargs: Any) -> MockConfigEntry:
    entry = add_entry(hass, **kwargs)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry
