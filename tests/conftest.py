"""Fixtures for Ukrposhta tests."""

from __future__ import annotations

import copy
from typing import Any

import pytest
from pytest_homeassistant.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)
from yarl import URL

from custom_components.ukr_poshta.api import (
    API_URL,
    NOTIFICATIONS_URL,
    OFFICES_URL,
    REDIRECT_URL,
)

from . import OFFICES, SHIPMENTS


class FakeApi:
    """my.ukrposhta.ua's shipment list: pages `items`, or answers `status`.

    Offices come from `offices`. A redirect answers `redirect_status` (with
    `redirect_answer` unless 200) and, with `move`, sends the parcel there and
    forbids another redirect, as Ukrposhta does.
    """

    def __init__(self) -> None:
        # Deep: a redirect changes them
        self.items: list[dict[str, Any]] = copy.deepcopy(SHIPMENTS)
        self.status = 200
        self.exc: BaseException | None = None
        self.requests: list[URL] = []
        self.notifications: Any = []
        self.notifications_status = 200
        self.notification_requests: list[URL] = []
        self.offices: dict[str, dict[str, Any]] = copy.deepcopy(OFFICES)
        self.office_requests: list[Any] = []
        self.office_exc: BaseException | None = None
        self.redirects: list[Any] = []
        self.redirect_status = 200
        self.redirect_answer: Any = None
        self.move = True

    async def respond(self, method: str, url: URL, data: Any):
        self.requests.append(url)
        if self.exc is not None:
            raise self.exc
        if self.status == 401:
            body = [{"code": 1, "message": "Invalid Token", "ErrorText": None}]
            return AiohttpClientMockResponse(method, url, status=401, json=body)
        if self.status != 200:
            return AiohttpClientMockResponse(
                method, url, status=self.status, text="<HTML>Access Denied</HTML>"
            )
        skip, limit = int(url.query["skip"]), int(url.query["limit"])
        return AiohttpClientMockResponse(
            method, url, json=self.items[skip : skip + limit]
        )

    async def notify(self, method: str, url: URL, data: Any):
        self.notification_requests.append(url)
        return AiohttpClientMockResponse(
            method, url, status=self.notifications_status, json=self.notifications
        )

    async def office(self, method: str, url: URL, data: Any):
        self.office_requests.append(data)
        if self.office_exc is not None:
            raise self.office_exc
        postcode = data["p_json"]["select_params"]["filter"]["$and"][0]["postcode"][
            "$eq"
        ]
        row = self.offices.get(postcode)
        return AiohttpClientMockResponse(method, url, json=[row] if row else [])

    async def redirect(self, method: str, url: URL, data: Any):
        self.redirects.append(copy.deepcopy(data))
        if self.redirect_status != 200:
            if isinstance(self.redirect_answer, str):
                return AiohttpClientMockResponse(
                    method, url, status=self.redirect_status, text=self.redirect_answer
                )
            return AiohttpClientMockResponse(
                method, url, status=self.redirect_status, json=self.redirect_answer
            )
        if self.move:
            office = self.offices[data["redirection_address"]["postcode"]]
            for item in self.items:
                if item["barcode"] == data["barcode"]:
                    shipment_data = item["shipment_data"]
                    shipment_data["recipientPostCode"] = office["postcode"]
                    shipment_data["recip_exec_subdiv"] = {
                        "id": f"9{office['mrz_nmbr']}",
                        "ext_id": str(office["mrz_nmbr"]),
                        "name_short": office["name_short"],
                        "name": office["name_short"],
                        "address": office["address"],
                    }
                    item["shipmentManagmentTest"]["redirection"].update(
                        IsAllowed=False,
                        ErrorMessage="Операція недоступна для цього відправлення",
                    )
        return AiohttpClientMockResponse(method, url, text="")


@pytest.fixture
def api(aioclient_mock: AiohttpClientMocker) -> FakeApi:
    """Answer HA's shared session (aioclient_mock replaces it) with a FakeApi."""
    fake = FakeApi()
    aioclient_mock.get(API_URL, side_effect=fake.respond)
    aioclient_mock.get(NOTIFICATIONS_URL, side_effect=fake.notify)
    aioclient_mock.post(OFFICES_URL, side_effect=fake.office)
    aioclient_mock.post(REDIRECT_URL, side_effect=fake.redirect)
    return fake
