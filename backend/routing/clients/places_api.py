"""US place suggestions for the origin/destination fields, from Photon (komoot's OSM search).

Usage terms of photon.komoot.io: free for projects "as long as the number of requests stay
in a reasonable limit"; heavy use is throttled or banned, and availability is not
guaranteed. Typeahead is one of its advertised uses. To stay well inside "reasonable":
the frontend debounces and waits for 3 characters, results are cached per normalized query,
and calls are spaced by a process-wide limiter. Nominatim is not used here: its policy
forbids autocomplete.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, NamedTuple, Protocol

import httpx
from cachetools import TTLCache

from routing.clients.base import (
    DEFAULT_BACKOFF_S,
    DEFAULT_USER_AGENT,
    InvalidResponseError,
    RateLimiter,
    json_body,
    send_with_retries,
)
from routing.clients.geocoding_api import normalize_query

SERVICE = "photon"
PHOTON_URL = "https://photon.komoot.io"

# Photon publishes no number. Two per second per process, on top of the debounce and cache,
# keeps a demo's traffic far below anything that could be called extensive.
PHOTON_LIMITER = RateLimiter(0.5)

MIN_QUERY_CHARS = 3
MAX_QUERY_CHARS = 200
MAX_LIMIT = 10
# Ask for more than the UI shows: results outside the US are dropped after the call, and one
# cached upstream answer then serves every limit.
_UPSTREAM_LIMIT = 15
# Towns, cities, neighbourhoods, streets, addresses and named places (POIs). States,
# counties and countries are left out: they are not somewhere a truck starts or stops.
_LAYERS = ("city", "locality", "district", "street", "house", "other")

_CACHE_TTL_S = 24 * 3600
_CACHE_SIZE = 4096

US_STATES = {
    "Alabama": "AL", "Alaska": "AK", "Arizona": "AZ", "Arkansas": "AR", "California": "CA",
    "Colorado": "CO", "Connecticut": "CT", "Delaware": "DE", "District of Columbia": "DC",
    "Florida": "FL", "Georgia": "GA", "Hawaii": "HI", "Idaho": "ID", "Illinois": "IL",
    "Indiana": "IN", "Iowa": "IA", "Kansas": "KS", "Kentucky": "KY", "Louisiana": "LA",
    "Maine": "ME", "Maryland": "MD", "Massachusetts": "MA", "Michigan": "MI",
    "Minnesota": "MN", "Mississippi": "MS", "Missouri": "MO", "Montana": "MT",
    "Nebraska": "NE", "Nevada": "NV", "New Hampshire": "NH", "New Jersey": "NJ",
    "New Mexico": "NM", "New York": "NY", "North Carolina": "NC", "North Dakota": "ND",
    "Ohio": "OH", "Oklahoma": "OK", "Oregon": "OR", "Pennsylvania": "PA",
    "Rhode Island": "RI", "South Carolina": "SC", "South Dakota": "SD", "Tennessee": "TN",
    "Texas": "TX", "Utah": "UT", "Vermont": "VT", "Virginia": "VA", "Washington": "WA",
    "West Virginia": "WV", "Wisconsin": "WI", "Wyoming": "WY",
}  # fmt: skip


class SearchBox(NamedTuple):
    west: float
    south: float
    east: float
    north: float


@dataclass(frozen=True, slots=True)
class PlaceSuggestion:
    label: str  # "Denver, CO" or "123 Main St, Denver, CO"
    name: str
    state: str | None  # two-letter code
    lat: float
    lon: float


class PlaceSearch(Protocol):
    def suggest(self, query: str, limit: int) -> list[PlaceSuggestion]: ...


def _text(props: dict[str, Any], key: str) -> str:
    value = props.get(key)
    return value.strip() if isinstance(value, str) else ""


def _label(props: dict[str, Any], state: str | None) -> tuple[str, str] | None:
    """(label, name) for a US result, or None if it has nothing to call it by."""
    kind = _text(props, "type")
    name = _text(props, "name")
    city = _text(props, "city")
    if kind == "house" and not name:
        # A bare address; a named one (an airport, a warehouse) keeps its name.
        street = _text(props, "street")
        if not street:
            return None
        name = f"{_text(props, 'housenumber')} {street}".strip()
    if not name:
        return None
    parts = [name]
    # Anything smaller than a town is placed in its city ("Chinatown, New York, NY").
    if kind != "city" and city and city != name:
        parts.append(city)
    if state:
        parts.append(state)
    return ", ".join(parts), name


def _rank(props: dict[str, Any]) -> int:
    """0 towns, cities and addresses; 1 neighbourhoods; 2 everything else.

    Photon ranks administrative areas such as Michigan's townships alongside real towns, and
    natural features ("Chihuahuan Desert") too; a driver is looking for a place to load or
    unload, so those move down. The order inside each group stays Photon's.
    """
    kind = _text(props, "type")
    if kind in ("house", "street") or (kind == "city" and _text(props, "osm_key") == "place"):
        return 0
    if kind in ("district", "locality"):
        return 1
    return 2


def parse_suggestions(data: object) -> list[PlaceSuggestion]:
    """US results from a Photon GeoJSON answer, best kinds first, without duplicate labels."""
    if not isinstance(data, dict) or not isinstance(data.get("features"), list):
        raise InvalidResponseError(SERVICE, "expected a GeoJSON FeatureCollection")
    ranked: list[tuple[int, PlaceSuggestion]] = []
    seen: set[str] = set()
    for feature in data["features"]:
        props = feature.get("properties") if isinstance(feature, dict) else None
        geometry = feature.get("geometry") if isinstance(feature, dict) else None
        if not isinstance(props, dict) or not isinstance(geometry, dict):
            continue
        if _text(props, "countrycode").upper() != "US":
            continue
        if _text(props, "type") not in _LAYERS:
            continue
        try:
            lon, lat = (float(v) for v in geometry["coordinates"][:2])
        except (KeyError, TypeError, ValueError):
            continue
        state = US_STATES.get(_text(props, "state"))
        labelled = _label(props, state)
        if labelled is None or labelled[0] in seen:
            continue
        seen.add(labelled[0])
        ranked.append((_rank(props), PlaceSuggestion(labelled[0], labelled[1], state, lat, lon)))
    ranked.sort(key=lambda pair: pair[0])  # stable: keeps Photon's order within a rank
    return [suggestion for _, suggestion in ranked]


class PhotonClient:
    def __init__(
        self,
        *,
        base_url: str = PHOTON_URL,
        user_agent: str = DEFAULT_USER_AGENT,
        transport: httpx.BaseTransport | None = None,
        timeout_s: float = 4.0,
        limiter: RateLimiter | None = PHOTON_LIMITER,
        search_box: SearchBox | Sequence[float] | None = None,  # west, south, east, north
        retries: int = 1,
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
        self._box = None if search_box is None else SearchBox(*search_box)
        self._retries = retries
        self._backoff_s = backoff_s
        self._sleep = sleep
        self._cache: TTLCache[str, list[PlaceSuggestion]] = TTLCache(_CACHE_SIZE, _CACHE_TTL_S)
        self._lock = threading.Lock()

    def suggest(self, query: str, limit: int = 6) -> list[PlaceSuggestion]:
        key = normalize_query(query)
        if not MIN_QUERY_CHARS <= len(key) <= MAX_QUERY_CHARS:
            raise ValueError(
                f"query must be {MIN_QUERY_CHARS} to {MAX_QUERY_CHARS} characters long"
            )
        if not 1 <= limit <= MAX_LIMIT:
            raise ValueError(f"limit must be 1 to {MAX_LIMIT}")
        with self._lock:
            cached = self._cache.get(key)
        if cached is None:
            cached = self._lookup(key)
            with self._lock:
                self._cache[key] = cached
        return cached[:limit]

    def _lookup(self, query: str) -> list[PlaceSuggestion]:
        params: list[tuple[str, str | int]] = [
            ("q", query),
            ("limit", _UPSTREAM_LIMIT),
            ("lang", "en"),
        ]
        params += [("layer", layer) for layer in _LAYERS]
        if self._box is not None:
            params.append(("bbox", ",".join(f"{v:g}" for v in self._box)))
        request = self._http.build_request("GET", f"{self._base_url}/api", params=params)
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
        return parse_suggestions(json_body(response, SERVICE))
