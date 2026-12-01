"""Client for the Águas de Coimbra digital portal (bdigital)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
import logging
from typing import Any

import aiohttp

from .const import (
    API_KEY,
    BRAND_CODE,
    ENDPOINT_CONSUMPTION,
    ENDPOINT_LOGIN,
    ENDPOINT_SUBSCRIPTIONS,
    PRODUCT_CODE,
    REQUEST_TIMEOUT,
)

_LOGGER = logging.getLogger(__name__)

HEADER_API_KEY = "api-key"
HEADER_AUTH_TOKEN = "X-Auth-Token"


class AguasCoimbraError(Exception):
    """Base error."""


class AguasCoimbraAuthError(AguasCoimbraError):
    """Credentials rejected."""


class AguasCoimbraConnectionError(AguasCoimbraError):
    """Portal unreachable or returned something unexpected."""


@dataclass(frozen=True, slots=True)
class Reading:
    """One consumption interval from the portal's load curve."""

    timestamp: datetime  # timezone-aware
    liters: float
    raw: dict[str, Any]


def parse_readings(data: list[dict[str, Any]], default_tz: Any) -> list[Reading]:
    """Turn the raw portal payload into sorted, timezone-aware readings."""
    readings: list[Reading] = []
    for item in data:
        raw_date = item.get("date")
        value = item.get("consumption")
        if raw_date is None or value is None:
            continue
        try:
            ts = datetime.fromisoformat(str(raw_date).replace("Z", "+00:00"))
            liters = float(value)
        except (TypeError, ValueError):
            _LOGGER.debug("Skipping unparsable reading: %s", item)
            continue
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=default_tz)
        readings.append(Reading(timestamp=ts, liters=liters, raw=item))
    readings.sort(key=lambda r: r.timestamp)
    return readings


class AguasCoimbraApi:
    """Thin async client; logs in lazily and once more on an expired token."""

    def __init__(
        self, session: aiohttp.ClientSession, username: str, password: str
    ) -> None:
        self._session = session
        self._username = username
        self._password = password
        self._token: str | None = None

    async def login(self) -> None:
        """Authenticate and keep the session token."""
        try:
            async with self._session.post(
                ENDPOINT_LOGIN,
                json={"username": self._username, "password": self._password},
                headers={
                    HEADER_API_KEY: API_KEY,
                    "Accept": "application/json, text/plain, */*",
                },
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
            ) as resp:
                if resp.status in (400, 401, 403):
                    raise AguasCoimbraAuthError(f"Login rejected (HTTP {resp.status})")
                if resp.status != 200:
                    raise AguasCoimbraConnectionError(
                        f"Login failed (HTTP {resp.status})"
                    )
                token = resp.headers.get(HEADER_AUTH_TOKEN)
                if not token:
                    # The portal answers 200 without a token on bad credentials.
                    raise AguasCoimbraAuthError("Login returned no token")
                self._token = token
        except (aiohttp.ClientError, TimeoutError) as err:
            raise AguasCoimbraConnectionError(f"Cannot reach portal: {err}") from err

    async def _get(self, url: str, params: dict[str, str] | None = None) -> Any:
        if self._token is None:
            await self.login()
        for attempt in (1, 2):
            try:
                async with self._session.get(
                    url,
                    params=params,
                    headers={
                        HEADER_API_KEY: API_KEY,
                        HEADER_AUTH_TOKEN: self._token or "",
                        "Accept": "application/json",
                    },
                    timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
                ) as resp:
                    if resp.status in (401, 403) and attempt == 1:
                        _LOGGER.debug("Token expired, logging in again")
                        await self.login()
                        continue
                    if resp.status in (401, 403):
                        raise AguasCoimbraAuthError(
                            f"Access denied (HTTP {resp.status})"
                        )
                    if resp.status != 200:
                        raise AguasCoimbraConnectionError(
                            f"{url} returned HTTP {resp.status}"
                        )
                    return await resp.json(content_type=None)
            except (aiohttp.ClientError, TimeoutError, ValueError) as err:
                raise AguasCoimbraConnectionError(f"Request failed: {err}") from err
        raise AguasCoimbraConnectionError("Unreachable")  # pragma: no cover

    async def get_subscriptions(self) -> list[dict[str, Any]]:
        """Contracts on the account (each has a subscriptionId)."""
        data = await self._get(ENDPOINT_SUBSCRIPTIONS)
        return data if isinstance(data, list) else []

    async def get_consumption(
        self, meter_number: str, subscription_id: str, start: date, end: date
    ) -> list[dict[str, Any]]:
        """Raw load-curve readings between two dates (inclusive)."""
        data = await self._get(
            ENDPOINT_CONSUMPTION,
            {
                "codigoMarca": BRAND_CODE,
                "codigoProduto": PRODUCT_CODE,
                "numeroContador": meter_number,
                "subscriptionId": subscription_id,
                "initialDate": start.isoformat(),
                "finalDate": end.isoformat(),
            },
        )
        if not isinstance(data, list):
            raise AguasCoimbraConnectionError(
                f"Unexpected consumption payload: {type(data).__name__}"
            )
        return data
