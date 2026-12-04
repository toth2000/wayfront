from collections.abc import Iterator
from typing import Any

import pytest

from routing.clients.geocoding_api import NominatimClient, SuggestionCheckedGeocoder
from routing.services import providers


@pytest.fixture(autouse=True)
def fresh_providers() -> Iterator[None]:
    providers.reset()
    yield
    providers.reset()


def test_live_geocoding_checks_the_place_search_first(settings: Any) -> None:
    settings.WAYFRONT_LIVE_APIS = True
    assert isinstance(providers.geocoder(), SuggestionCheckedGeocoder)


def test_offline_geocoding_replays_nominatim_only(settings: Any) -> None:
    settings.WAYFRONT_LIVE_APIS = False
    assert isinstance(providers.geocoder(), NominatimClient)
