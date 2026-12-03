"""Geocoding with Nominatim (OpenStreetMap).

Usage policy (https://operations.osmfoundation.org/policies/nominatim/): an identifying
User-Agent, at most 1 request per second, cached results, no client-side autocomplete.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

import httpx
from cachetools import TTLCache

from routing.clients.base import (
    DEFAULT_BACKOFF_S,
    DEFAULT_RETRIES,
    DEFAULT_USER_AGENT,
    GeocodingNotFoundError,
    InvalidResponseError,
    RateLimiter,
    json_body,
    send_with_retries,
)

SERVICE = "nominatim"
NOMINATIM_URL = "https://nominatim.openstreetmap.org"

# Shared by every NominatimClient in the process: the 1 req/s limit is per application.
# Per-process only: each warm Lambda container has its own 1 req/s budget (see RateLimiter).
NOMINATIM_LIMITER = RateLimiter(1.0)

# The app is US-only (miles, lb, US load limits), so ambiguous names resolve inside the US.
DEFAULT_COUNTRY_CODES = "us"

_CACHE_TTL_S = 24 * 3600
_CACHE_SIZE = 2048


@dataclass(frozen=True, slots=True)
class GeocodeResult:
    lat: float
    lon: float
    display_name: str


class Geocoder(Protocol):
    def geocode(self, query: str) -> GeocodeResult: ...


def normalize_query(query: str) -> str:
    return " ".join(query.split()).casefold()


class NominatimClient:
    def __init__(
        self,
        *,
        base_url: str = NOMINATIM_URL,
        user_agent: str = DEFAULT_USER_AGENT,
        transport: httpx.BaseTransport | None = None,
        timeout_s: float = 6.0,
        limiter: RateLimiter | None = NOMINATIM_LIMITER,
        country_codes: str | None = DEFAULT_COUNTRY_CODES,  # None or "" searches worldwide
        retries: int = DEFAULT_RETRIES,
        backoff_s: float = DEFAULT_BACKOFF_S,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._http = httpx.Client(
            transport=transport,
            timeout=timeout_s,
            headers={"User-Agent": user_agent, "Accept": "application/json"},
        )
        self._limiter = limiter
        self._country_codes = country_codes
        self._retries = retries
        self._backoff_s = backoff_s
        self._sleep = sleep
        # Not-found results are cached too, so a repeated typo does not hit the service again.
        self._cache: TTLCache[str, GeocodeResult | None] = TTLCache(_CACHE_SIZE, _CACHE_TTL_S)
        self._lock = threading.Lock()

    def geocode(self, query: str) -> GeocodeResult:
        key = normalize_query(query)
        if not key:
            raise ValueError("query must not be empty")
        with self._lock:
            hit = key in self._cache
            cached = self._cache.get(key)
        if hit:
            if cached is None:
                raise GeocodingNotFoundError(SERVICE, query)
            return cached

        result = self._lookup(key)
        with self._lock:
            self._cache[key] = result
        if result is None:
            raise GeocodingNotFoundError(SERVICE, query)
        return result

    def _lookup(self, query: str) -> GeocodeResult | None:
        params: dict[str, str | int] = {"q": query, "format": "jsonv2", "limit": 1}
        if self._country_codes:
            params["countrycodes"] = self._country_codes
        request = self._http.build_request("GET", f"{self._base_url}/search", params=params)
        response = send_with_retries(
            self._http,
            request,
            service=SERVICE,
            retries=self._retries,
            backoff_s=self._backoff_s,
            limiter=self._limiter,
            sleep=self._sleep,
        )
        if response.status_code != 200:
            raise InvalidResponseError(SERVICE, f"HTTP {response.status_code}")
        data = json_body(response, SERVICE)
        if not isinstance(data, list):
            raise InvalidResponseError(SERVICE, "expected a JSON list")
        if not data:
            return None
        first = data[0]
        try:
            return GeocodeResult(
                lat=float(first["lat"]),
                lon=float(first["lon"]),
                display_name=str(first.get("display_name", query)),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise InvalidResponseError(SERVICE, "result has no usable lat/lon") from exc
