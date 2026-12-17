"""Fixtures for Ukrposhta tests."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import pytest
from pytest_homeassistant.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)
from yarl import URL

from homeassistant.core import HomeAssistant

from custom_components.ukrposhta.api import API_URL

from . import SHIPMENTS


class FakeApi:
    """my.ukrposhta.ua's shipment list: pages `items`, or answers `status`."""

    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = list(SHIPMENTS)
        self.status = 200
        self.exc: BaseException | None = None
        self.requests: list[URL] = []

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


@pytest.fixture
def api(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker):
    """Route the integration's own sessions to a FakeApi."""
    fake = FakeApi()
    aioclient_mock.get(API_URL, side_effect=fake.respond)

    def create_session():
        return aioclient_mock.create_session(hass.loop)

    with (
        patch("custom_components.ukrposhta.create_session", create_session),
        patch("custom_components.ukrposhta.config_flow.create_session", create_session),
    ):
        yield fake
