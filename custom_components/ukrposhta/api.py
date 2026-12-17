"""Client for the my.ukrposhta.ua shipments API.

Errors carry only status codes and exception types: never the token, the client
ID (it is in the URL), barcodes or response bodies.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
import json
from typing import Any

import aiohttp
from aiohttp import hdrs

from homeassistant.util import dt as dt_util
from homeassistant.util.ssl import client_context

API_URL = "https://my.ukrposhta.ua/ok/25/201/v1/shipments/get-shipment"
PAGE_SIZE = 20
MAX_PAGES = 25
TIMEOUT = aiohttp.ClientTimeout(total=30)


class UkrposhtaError(Exception):
    """Base error."""


class InvalidToken(UkrposhtaError):
    """The token isn't a JWT with an expiry and an account."""


class AuthFailed(UkrposhtaError):
    """Ukrposhta rejected the token."""


class TokenExpired(AuthFailed):
    """The token is past its expiry; nothing was sent."""


class CannotConnect(UkrposhtaError):
    """Network, TLS or timeout error."""


class ApiError(UkrposhtaError):
    """Any other answer than a list of shipments: 403, 429, 5xx, bad body."""

    def __init__(self, status: int, reason: str = "") -> None:
        super().__init__(f"HTTP {status}{f' ({reason})' if reason else ''}")
        self.status = status


@dataclass(frozen=True)
class Token:
    """A decoded A_JWT; the signature isn't checked."""

    value: str
    account_id: str
    expires: datetime
    kind: str | None

    @property
    def expired(self) -> bool:
        return self.expires <= dt_util.utcnow()

    @property
    def fingerprint(self) -> str:
        return hashlib.sha256(self.value.encode()).hexdigest()[:8]


def clean(value: str) -> str:
    """Strip what comes along when copying from browser storage."""
    value = value.strip().strip('"').strip()
    return value.removeprefix("Bearer ").strip()


def decode_token(value: str) -> Token:
    """Read the account and expiry from a token."""
    parts = value.split(".")
    if len(parts) != 3:
        raise InvalidToken
    try:
        payload = json.loads(
            base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4))
        )
    except ValueError as err:
        raise InvalidToken from err

    if not isinstance(payload, dict):
        raise InvalidToken
    exp = payload.get("exp")
    account_id = payload.get("account_id")
    if isinstance(exp, bool) or not isinstance(exp, int | float) or not account_id:
        raise InvalidToken
    try:
        expires = datetime.fromtimestamp(exp, UTC)
    except (OverflowError, OSError, ValueError) as err:
        raise InvalidToken from err
    kind = payload.get("type")
    return Token(
        value, str(account_id), expires, kind if isinstance(kind, str) else None
    )


def create_session() -> aiohttp.ClientSession:
    """A session that sends no User-Agent.

    Akamai answers 403 to aiohttp's default one; HA's shared session always
    sets its own, so it can't be used.
    """
    return aiohttp.ClientSession(
        connector=aiohttp.TCPConnector(ssl=client_context()),
        skip_auto_headers=(hdrs.USER_AGENT,),
        timeout=TIMEOUT,
    )


def _looks_like_shipment(item: Any) -> bool:
    return (
        isinstance(item, dict)
        and isinstance(item.get("barcode"), str)
        and isinstance(item.get("shipment_data"), dict)
    )


class UkrposhtaClient:
    """Reads the account's shipments; never logs in or renews the token."""

    def __init__(
        self, session: aiohttp.ClientSession, token: Token, client_id: str
    ) -> None:
        self._session = session
        self.token = token
        self._client_id = client_id
        self.last_status: int | None = None
        self.last_count: int | None = None

    async def async_validate(self) -> None:
        """Read the first page."""
        await self._async_get_page(0)

    async def async_get_shipments(self) -> list[dict[str, Any]]:
        """All shipments, paging the way the app does: until an empty page."""
        items: list[dict[str, Any]] = []
        for _ in range(MAX_PAGES):
            page = await self._async_get_page(len(items))
            if not page:
                break
            items.extend(page)
        self.last_count = len(items)
        return items

    async def _async_get_page(self, skip: int) -> list[dict[str, Any]]:
        if self.token.expired:
            raise TokenExpired
        try:
            async with self._session.get(
                API_URL,
                params={"skip": skip, "limit": PAGE_SIZE, "clientId": self._client_id},
                headers={
                    hdrs.AUTHORIZATION: f"Bearer {self.token.value}",
                    hdrs.ACCEPT: "application/json",
                },
            ) as response:
                self.last_status = response.status
                # A 401 body is a list too: [{"code": 1, "message": "Invalid Token"}]
                if response.status == 401:
                    raise AuthFailed
                if response.status != 200:
                    raise ApiError(response.status)
                try:
                    data = await response.json(content_type=None)
                except ValueError as err:
                    raise ApiError(response.status, "not JSON") from err
        except (aiohttp.ClientError, TimeoutError) as err:
            raise CannotConnect(type(err).__name__) from err

        if not isinstance(data, list) or (data and not _looks_like_shipment(data[0])):
            raise ApiError(200, "unexpected response")
        return data
