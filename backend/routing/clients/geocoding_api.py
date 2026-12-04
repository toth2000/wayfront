"""Geocoding with Nominatim (OpenStreetMap).

Usage policy (https://operations.osmfoundation.org/policies/nominatim/): an identifying
User-Agent, at most 1 request per second, cached results, no client-side autocomplete.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Sized
from dataclasses import dataclass
from typing import Protocol

import httpx
from cachetools import TTLCache

from routing.clients.base import (
    DEFAULT_BACKOFF_S,
    DEFAULT_RETRIES,
    DEFAULT_USER_AGENT,
    ExternalAPIError,
    GeocodingNotFoundError,
    InvalidResponseError,
    RateLimiter,
    json_body,
    send_with_retries,
)

logger = logging.getLogger(__name__)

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
    display_name: str  # Nominatim's full name: "Montauk, Suffolk County, New York, United States"
    label: str = ""  # short, like a picked suggestion: "Montauk, NY"; empty if none could be built


# Results that are a town in themselves: naming the town they are in would repeat or mislead
# (a village is often inside a larger "town" in New York and New England).
_SETTLEMENTS = frozenset({"city", "town", "village", "hamlet", "municipality", "census"})
_LOCALITY_KEYS = ("city", "town", "village", "hamlet")


def short_label(item: dict[str, object]) -> str:
    """ "City, ST" or "Place, City, ST" from a result with ``addressdetails``; "" if unusable.

    Mirrors the place suggestions' labels, so a typed and a picked place read the same in
    reasons and errors.
    """
    address = item.get("address")
    if not isinstance(address, dict):
        return ""

    def text(mapping: dict[str, object], key: str) -> str:
        value = mapping.get(key)
        return value.strip() if isinstance(value, str) else ""

    locality = next((text(address, k) for k in _LOCALITY_KEYS if text(address, k)), "")
    name = text(item, "name")
    if not name:
        # A bare street address.
        name = f"{text(address, 'house_number')} {text(address, 'road')}".strip() or locality
    if not name:
        return ""

    parts = [name]
    if text(item, "addresstype") not in _SETTLEMENTS and locality and locality != name:
        parts.append(locality)
    iso = text(address, "ISO3166-2-lvl4")  # "US-NY"
    state = iso.removeprefix("US-") if iso.startswith("US-") else text(address, "state")
    if state:
        parts.append(state)
    return ", ".join(parts)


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
        params: dict[str, str | int] = {
            "q": query,
            "format": "jsonv2",
            "limit": 1,
            "addressdetails": 1,
        }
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
                label=short_label(first),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise InvalidResponseError(SERVICE, "result has no usable lat/lon") from exc


class PlaceSuggester(Protocol):
    def suggest(self, query: str, limit: int) -> Sized: ...


class SuggestionCheckedGeocoder:
    """A geocoder that answers "not found" at once when the place search has nothing either.

    Nominatim can take 15 s or more on multi-word nonsense ("asdf qwer main street
    springfield") while it tries combinations of the words, and longer than the client's
    timeout, so the retry is what finally answers. Photon, which the place suggestions already
    use, answers the same text in about a second and is fuzzier: when it has no US match, the
    text names no place a truck can drive to. Anything it does match, and anything it cannot
    answer (down, rate-limited), still goes to the wrapped geocoder for the coordinates.
    """

    def __init__(
        self,
        geocoder: Geocoder,
        places: PlaceSuggester,
        *,
        min_chars: int,
        max_chars: int,
    ) -> None:
        self._geocoder = geocoder
        self._places = places
        self._min_chars = min_chars
        self._max_chars = max_chars

    def geocode(self, query: str) -> GeocodeResult:
        key = normalize_query(query)
        if self._min_chars <= len(key) <= self._max_chars:
            try:
                matches = len(self._places.suggest(key, 1))
            except ExternalAPIError as exc:
                logger.info("place search unavailable for the not-found check: %s", exc)
            else:
                if matches == 0:
                    raise GeocodingNotFoundError(SERVICE, query)
        return self._geocoder.geocode(query)
