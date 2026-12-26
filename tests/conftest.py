"""Fixtures for Ukrposhta tests."""

from __future__ import annotations

from typing import Any

import pytest
from pytest_homeassistant.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)
from yarl import URL

from custom_components.ukr_poshta.api import API_URL, NOTIFICATIONS_URL

from . import SHIPMENTS


class FakeApi:
    """my.ukrposhta.ua's shipment list: pages `items`, or answers `status`."""

    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = list(SHIPMENTS)
        self.status = 200
        self.exc: BaseException | None = None
        self.requests: list[URL] = []
        self.notifications: Any = []
        self.notifications_status = 200
        self.notification_requests: list[URL] = []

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


@pytest.fixture
def api(aioclient_mock: AiohttpClientMocker) -> FakeApi:
    """Answer HA's shared session (aioclient_mock replaces it) with a FakeApi."""
    fake = FakeApi()
    aioclient_mock.get(API_URL, side_effect=fake.respond)
    aioclient_mock.get(NOTIFICATIONS_URL, side_effect=fake.notify)
    return fake
