"""Build the external clients from settings. One instance of each per process.

The clients hold the TTL caches and the process-wide rate limiters, so they must outlive a
single request. With ``WAYFRONT_LIVE_APIS`` off, every client replays recorded fixtures and
the clock is pinned to the moment the fixture trip was recorded; otherwise the recorded
departure would already be in the past and no plan could be made offline.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from functools import cache
from typing import Any

import httpx
from django.conf import settings

from routing.clients.fixtures import FIXTURES_DIR, FixtureTransport
from routing.clients.geocoding_api import Geocoder, NominatimClient, SuggestionCheckedGeocoder
from routing.clients.places_api import MAX_QUERY_CHARS, MIN_QUERY_CHARS, PhotonClient
from routing.clients.routing_api import MapboxProvider, OSRMProvider, RouteFinder, RoutingProvider
from routing.clients.weather_api import OpenMeteoClient
from routing.services.geometry import CONTINENTAL_US

FIXTURE_TRIP_FILE = FIXTURES_DIR / "trips" / "denver_chicago.json"


def live() -> bool:
    return bool(settings.WAYFRONT_LIVE_APIS)


@cache
def _fixture_transport() -> FixtureTransport:
    return FixtureTransport()


def _transport() -> httpx.BaseTransport | None:
    return None if live() else _fixture_transport()


def _offline_kwargs() -> dict[str, Any]:
    # Rate limits protect the real services; replaying fixtures needs no spacing.
    return {} if live() else {"limiter": None}


@cache
def geocoder() -> Geocoder:
    nominatim = NominatimClient(
        user_agent=settings.WAYFRONT_USER_AGENT,
        country_codes=settings.WAYFRONT_GEOCODE_COUNTRIES or None,
        transport=_transport(),
        **_offline_kwargs(),
    )
    if not live():
        # The check only saves waiting on live Nominatim; replayed fixtures answer at once.
        return nominatim
    return SuggestionCheckedGeocoder(
        nominatim, places(), min_chars=MIN_QUERY_CHARS, max_chars=MAX_QUERY_CHARS
    )


@cache
def places() -> PhotonClient:
    return PhotonClient(
        user_agent=settings.WAYFRONT_USER_AGENT,
        transport=_transport(),
        search_box=CONTINENTAL_US,
        **_offline_kwargs(),
    )


@cache
def route_finder() -> RouteFinder:
    provider: RoutingProvider
    if settings.MAPBOX_TOKEN:
        provider = MapboxProvider(
            settings.MAPBOX_TOKEN, user_agent=settings.WAYFRONT_USER_AGENT, transport=_transport()
        )
    else:
        provider = OSRMProvider(
            user_agent=settings.WAYFRONT_USER_AGENT, transport=_transport(), **_offline_kwargs()
        )
    return RouteFinder(provider)


@cache
def weather() -> OpenMeteoClient:
    return OpenMeteoClient(user_agent=settings.WAYFRONT_USER_AGENT, transport=_transport(), now=now)


@cache
def _fixture_now() -> datetime:
    recorded_at = json.loads(FIXTURE_TRIP_FILE.read_text())["recorded_at"]
    return datetime.fromisoformat(recorded_at)


def now() -> datetime:
    return datetime.now(UTC) if live() else _fixture_now()


def duration_factor() -> float:
    return float(settings.TRUCK_DURATION_FACTOR)


def reset() -> None:
    """Drop the cached clients so the next call rebuilds them from current settings."""
    for factory in (_fixture_transport, geocoder, places, route_finder, weather, _fixture_now):
        factory.cache_clear()
