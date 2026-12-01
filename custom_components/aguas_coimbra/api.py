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
    ENDPOINT_METERS,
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
class MeterKey:
    """How the portal identifies a meter in consumption queries."""

    number: str
    brand: str = BRAND_CODE
    product: str = PRODUCT_CODE


def _norm(value: Any) -> str:
    return str(value).strip().lstrip("0").lower()


def meter_keys(meters: list[dict[str, Any]]) -> list[MeterKey]:
    """All meters in a getContadores answer."""
    out: list[MeterKey] = []
    for meter in meters:
        key = meter.get("chaveContador")
        key = key if isinstance(key, dict) else meter
        if (number := key.get("numeroContador")) is None:
            continue
        out.append(
            MeterKey(
                number=str(number).strip(),
                brand=str(key.get("codigoMarca") or meter.get("codigoMarca") or BRAND_CODE),
                product=str(
                    key.get("codigoProduto") or meter.get("codigoProduto") or PRODUCT_CODE
                ),
            )
        )
    return out


def find_meter(meters: list[dict[str, Any]], wanted: str) -> MeterKey | None:
    """Pick the meter matching `wanted` from a getContadores answer."""
    return next((m for m in meter_keys(meters) if _norm(m.number) == _norm(wanted)), None)


@dataclass(frozen=True, slots=True)
class MeterStatus:
    """Register and billing dates the portal reports for a meter."""

    register_m3: float | None = None
    register_time: datetime | None = None
    register_origin: str | None = None
    billed_register_m3: float | None = None
    last_billed_reading: datetime | None = None
    next_reading_from: datetime | None = None
    next_reading_to: datetime | None = None


def _ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _num(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def meter_status(meter: dict[str, Any]) -> MeterStatus:
    """Extract register reading and billing dates from a getContadores row."""
    latest: dict[str, Any] = {}
    readings = (meter.get("ultimaLeitura") or {}).get("leituras") or []
    if readings:
        latest = max(readings, key=lambda r: str(r.get("dataLeitura") or ""))
    funcs = meter.get("funcoesContador") or []
    func = funcs[0] if funcs else {}
    return MeterStatus(
        register_m3=_num(latest.get("leitura")),
        register_time=_ts(latest.get("dataLeitura")),
        register_origin=latest.get("origem"),
        billed_register_m3=_num(func.get("ultimaLeitura")),
        last_billed_reading=_ts(func.get("dataUltimaLeitura")),
        next_reading_from=_ts(func.get("dataInicioComunicacao")),
        next_reading_to=_ts(func.get("dataFimComunicacao")),
    )


def raw_meter(meters: list[dict[str, Any]], number: str) -> dict[str, Any] | None:
    """The getContadores row for a meter number."""
    for meter in meters:
        if [k for k in meter_keys([meter]) if _norm(k.number) == _norm(number)]:
            return meter
    return None


def meter_label(meter: dict[str, Any]) -> str:
    """Human label for a getContadores row."""
    keys = meter_keys([meter])
    number = keys[0].number if keys else "?"
    model = str(meter.get("descMarca") or meter.get("descModelo") or "").strip()
    return f"{number} – {model}" if model else number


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

    async def get_meters(self, subscription_id: str) -> list[dict[str, Any]]:
        """Meters on a contract, with the codes consumption queries need."""
        data = await self._get(ENDPOINT_METERS, {"subscriptionId": subscription_id})
        return data if isinstance(data, list) else []

    async def get_consumption(
        self, meter: MeterKey, subscription_id: str, start: date, end: date
    ) -> list[dict[str, Any]]:
        """Raw load-curve readings between two dates (inclusive)."""
        data = await self._get(
            ENDPOINT_CONSUMPTION,
            {
                "codigoMarca": meter.brand,
                "codigoProduto": meter.product,
                "numeroContador": meter.number,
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
