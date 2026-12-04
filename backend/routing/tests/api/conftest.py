from collections.abc import Iterator
from typing import Any

import pytest
from django.test import Client

from routing.services import providers
from routing.tests.clients.helpers import TRIP

ALLOWED_ORIGIN = "http://localhost:5173"


@pytest.fixture(autouse=True)
def offline(settings: Any) -> Iterator[None]:
    """Recorded fixtures, OSRM (not Mapbox), fresh clients and caches for every test."""
    settings.WAYFRONT_LIVE_APIS = False
    settings.MAPBOX_TOKEN = ""
    settings.WAYFRONT_GEOCODE_COUNTRIES = "us"
    settings.CORS_ALLOWED_ORIGINS = [ALLOWED_ORIGIN]
    providers.reset()
    yield
    providers.reset()


@pytest.fixture
def api() -> Client:
    return Client()


def plan_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "origin": TRIP["origin"]["query"],
        "destination": TRIP["destination"]["query"],
        "departure_iso": TRIP["departure_iso"],
        "load_lbs": 35_000,
        "interval_miles": TRIP["interval_miles"],
    }
    body.update(overrides)
    return body
