"""Tests for the Ukrposhta API client."""

from __future__ import annotations

from datetime import timedelta

import aiohttp
import pytest
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from homeassistant.core import HomeAssistant

from custom_components.ukrposhta.api import (
    API_URL,
    PAGE_SIZE,
    ApiError,
    AuthFailed,
    CannotConnect,
    InvalidToken,
    TokenExpired,
    UkrposhtaClient,
    UkrposhtaError,
    clean,
    create_session,
    decode_token,
)

from . import ACCOUNT_ID, CLIENT_ID, TOKEN, make_token, shipment
from .conftest import FakeApi


@pytest.fixture
async def make_client(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker):
    """A client on the mocked API; its sessions are closed after the test."""
    sessions = []

    def make(token: str = TOKEN) -> UkrposhtaClient:
        sessions.append(aioclient_mock.create_session(hass.loop))
        return UkrposhtaClient(sessions[-1], decode_token(token), CLIENT_ID)

    yield make
    for session in sessions:
        await session.close()


def test_decode_token() -> None:
    token = decode_token(TOKEN)
    assert token.account_id == ACCOUNT_ID
    assert token.kind == "Access"
    assert not token.expired
    assert len(token.fingerprint) == 8
    assert decode_token(make_token(expires_in=timedelta(seconds=-1))).expired


@pytest.mark.parametrize(
    "value",
    [
        "",
        "not-a-token",
        "a.b.c",
        "eyJhbGciOiJIUzI1NiJ9.WzFd.x",  # payload is a list
        make_token(account_id=None),
        "eyJhbGciOiJIUzI1NiJ9.eyJhY2NvdW50X2lkIjoiMSJ9.x",  # no exp
        "eyJhbGciOiJIUzI1NiJ9.eyJleHAiOnRydWUsImFjY291bnRfaWQiOiIxIn0.x",  # exp: true
    ],
)
def test_decode_invalid_token(value: str) -> None:
    with pytest.raises(InvalidToken):
        decode_token(value)


def test_clean() -> None:
    """Browser storage shows the values JSON-quoted."""
    assert clean(f' "{TOKEN}"\n') == TOKEN
    assert clean(f"Bearer {TOKEN}") == TOKEN
    assert clean(f'"{CLIENT_ID}"') == CLIENT_ID


async def test_session_sends_no_user_agent() -> None:
    session = create_session()
    try:
        assert "User-Agent" in session.skip_auto_headers
        assert "User-Agent" not in session.headers
    finally:
        await session.close()


async def test_pages_until_empty(
    make_client, hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, api: FakeApi
) -> None:
    api.items = [shipment(barcode=f"AA{n:09}UA") for n in range(PAGE_SIZE + 3)]
    client = make_client()

    items = await client.async_get_shipments()

    assert [x["barcode"] for x in items] == [x["barcode"] for x in api.items]
    assert [url.query["skip"] for url in api.requests] == ["0", str(PAGE_SIZE), "23"]
    assert client.last_count == PAGE_SIZE + 3
    assert client.last_status == 200
    _, url, _, headers = aioclient_mock.mock_calls[0]
    assert url.query["clientId"] == CLIENT_ID
    assert headers["Authorization"] == f"Bearer {TOKEN}"
    assert headers["Accept"] == "application/json"


async def test_empty_list(
    make_client, hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, api: FakeApi
) -> None:
    api.items = []
    assert await make_client().async_get_shipments() == []


async def test_expired_token_sends_nothing(
    make_client, hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, api: FakeApi
) -> None:
    client = make_client(make_token(expires_in=timedelta(seconds=-1)))
    with pytest.raises(TokenExpired):
        await client.async_get_shipments()
    assert api.requests == []


async def test_401_is_auth_failure(
    make_client, hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, api: FakeApi
) -> None:
    api.status = 401
    with pytest.raises(AuthFailed):
        await make_client().async_get_shipments()
    assert len(api.requests) == 1


@pytest.mark.parametrize("status", [403, 429, 500, 502, 503])
async def test_other_statuses_are_not_auth_failures(
    make_client,
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    api: FakeApi,
    status: int,
) -> None:
    api.status = status
    with pytest.raises(ApiError) as err:
        await make_client().async_get_shipments()
    assert not isinstance(err.value, AuthFailed)
    assert err.value.status == status


@pytest.mark.parametrize(
    "exc",
    [
        aiohttp.ClientConnectionError("x"),
        aiohttp.ServerDisconnectedError(),
        TimeoutError(),
    ],
)
async def test_network_errors(
    make_client,
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    api: FakeApi,
    exc,
) -> None:
    api.exc = exc
    with pytest.raises(CannotConnect):
        await make_client().async_get_shipments()


@pytest.mark.parametrize(
    "body",
    [{"data": []}, [{"code": 1}], ["x"], [{"barcode": "1", "shipment_data": None}]],
)
async def test_unexpected_body(
    make_client, hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, body
) -> None:
    aioclient_mock.get(API_URL, json=body)
    with pytest.raises(ApiError, match="unexpected response"):
        await make_client().async_get_shipments()


async def test_not_json(
    make_client, hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(API_URL, text="<html>")
    with pytest.raises(ApiError, match="not JSON"):
        await make_client().async_get_shipments()


@pytest.mark.parametrize("status", [401, 403, 500])
async def test_errors_carry_no_secrets(
    make_client,
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    api: FakeApi,
    status: int,
) -> None:
    api.status = status
    with pytest.raises(UkrposhtaError) as err:
        await make_client().async_get_shipments()
    text = f"{err.value!s} {err.value!r}"
    assert TOKEN not in text
    assert CLIENT_ID not in text
