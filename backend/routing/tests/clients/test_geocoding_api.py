import httpx
import pytest

from routing.clients.base import (
    DEFAULT_USER_AGENT,
    GeocodingNotFoundError,
    InvalidResponseError,
)
from routing.clients.fixtures import FixtureTransport
from routing.clients.geocoding_api import (
    NominatimClient,
    SuggestionCheckedGeocoder,
    normalize_query,
    short_label,
)
from routing.clients.places_api import MAX_QUERY_CHARS, MIN_QUERY_CHARS, PhotonClient
from routing.tests.clients.helpers import (
    TRIP,
    CountingLimiter,
    Scripted,
    SleepRecorder,
    no_sleep,
)


def make(
    transport: httpx.BaseTransport | None = None, **kwargs: object
) -> tuple[NominatimClient, httpx.BaseTransport, CountingLimiter]:
    transport = transport or FixtureTransport()
    limiter = CountingLimiter()
    client = NominatimClient(transport=transport, limiter=limiter, sleep=no_sleep, **kwargs)  # type: ignore[arg-type]
    return client, transport, limiter


def test_geocodes_a_recorded_city() -> None:
    client, _, _ = make()
    result = client.geocode("Denver, CO")
    assert result.lat == pytest.approx(39.739, abs=0.01)
    assert result.lon == pytest.approx(-104.985, abs=0.01)
    assert "Denver" in result.display_name
    assert result.label == "Denver, CO"


def test_sends_an_identifying_user_agent_and_minimal_params() -> None:
    client, transport, _ = make()
    client.geocode("Chicago, IL")
    assert isinstance(transport, FixtureTransport)
    request = transport.requests[0]
    assert request.headers["User-Agent"] == DEFAULT_USER_AGENT
    assert "python-httpx" not in request.headers["User-Agent"]
    assert request.url.params["format"] == "jsonv2"
    assert request.url.params["limit"] == "1"
    assert request.url.params["addressdetails"] == "1"


def test_results_are_cached_by_normalized_query() -> None:
    client, transport, limiter = make()
    first = client.geocode("Denver, CO")
    second = client.geocode("  denver,   co ")
    assert first == second
    assert isinstance(transport, FixtureTransport)
    assert len(transport.requests) == 1
    assert limiter.acquired == 1


def test_not_found_raises_and_is_cached() -> None:
    client, transport, _ = make()
    query = TRIP["not_found_query"]
    for _ in range(2):
        with pytest.raises(GeocodingNotFoundError) as exc:
            client.geocode(query)
        assert exc.value.query == query
    assert isinstance(transport, FixtureTransport)
    assert len(transport.requests) == 1


def test_empty_query_is_rejected_without_a_call() -> None:
    client, _, limiter = make()
    with pytest.raises(ValueError):
        client.geocode("   ")
    assert limiter.acquired == 0


def test_searches_the_us_by_default() -> None:
    client, transport, _ = make()
    client.geocode("Denver, CO")
    assert isinstance(transport, FixtureTransport)
    assert transport.requests[0].url.params["countrycodes"] == "us"


def test_country_codes_can_be_overridden() -> None:
    transport = Scripted(httpx.Response(200, json=[{"lat": "1.5", "lon": "2.5"}]))
    client, _, _ = make(transport, country_codes="us,ca")
    assert client.geocode("somewhere").lat == 1.5
    assert transport.requests[0].url.params["countrycodes"] == "us,ca"


@pytest.mark.parametrize("worldwide", [None, ""])
def test_no_country_filter_searches_worldwide(worldwide: str | None) -> None:
    transport = Scripted(httpx.Response(200, json=[{"lat": "1.5", "lon": "2.5"}]))
    client, _, _ = make(transport, country_codes=worldwide)
    client.geocode("somewhere")
    assert "countrycodes" not in transport.requests[0].url.params


def test_server_error_is_retried() -> None:
    sleep = SleepRecorder()
    transport = Scripted(httpx.Response(503), httpx.Response(200, json=[{"lat": "1", "lon": "2"}]))
    client = NominatimClient(transport=transport, limiter=None, sleep=sleep)
    assert client.geocode("x").lon == 2.0
    assert sleep.calls == [0.5]


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, json={"not": "a list"}),
        httpx.Response(200, json=[{"lat": "north"}]),
        httpx.Response(200, text="<html>oops</html>"),
        httpx.Response(403, text="blocked"),
    ],
)
def test_bad_responses_raise_invalid_response(response: httpx.Response) -> None:
    client, _, _ = make(Scripted(response))
    with pytest.raises(InvalidResponseError):
        client.geocode("x")


def test_normalize_query() -> None:
    assert normalize_query("  Denver,\tCO ") == "denver, co"


# --- Fast not-found through the place search -----------------------------------------------


def city(name: str, country: str) -> dict[str, object]:
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [-104.99, 39.74]},
        "properties": {
            "type": "city",
            "osm_key": "place",
            "name": name,
            "state": "Colorado",
            "countrycode": country,
        },
    }


US_FEATURE = city("Denver", "US")
CANADA_FEATURE = city("Toronto", "CA")
NOMINATIM_DENVER = [{"lat": "39.74", "lon": "-104.99", "display_name": "Denver, Colorado"}]


def photon(*responses: httpx.Response | Exception) -> tuple[PhotonClient, Scripted]:
    transport = Scripted(*responses)
    return PhotonClient(transport=transport, limiter=None, sleep=no_sleep), transport


def features(*items: object) -> httpx.Response:
    return httpx.Response(200, json={"type": "FeatureCollection", "features": list(items)})


def checked(places: PhotonClient, nominatim: Scripted) -> SuggestionCheckedGeocoder:
    client, _, _ = make(nominatim)
    return SuggestionCheckedGeocoder(
        client, places, min_chars=MIN_QUERY_CHARS, max_chars=MAX_QUERY_CHARS
    )


def test_nonsense_is_not_found_without_waiting_on_nominatim() -> None:
    # Nominatim would time out on this text and be retried; it must not be asked at all.
    places, _ = photon(features())
    nominatim = Scripted(httpx.ReadTimeout("slow"), httpx.ReadTimeout("slow"))
    geocoder = checked(places, nominatim)
    with pytest.raises(GeocodingNotFoundError) as exc:
        geocoder.geocode("asdfghjkl qwertyuiop zxcvbnm main street springfield")
    assert exc.value.query == "asdfghjkl qwertyuiop zxcvbnm main street springfield"
    assert nominatim.requests == []


def test_matches_outside_the_us_count_as_nothing() -> None:
    places, _ = photon(features(CANADA_FEATURE))
    nominatim = Scripted()
    with pytest.raises(GeocodingNotFoundError):
        checked(places, nominatim).geocode("Toronto")
    assert nominatim.requests == []


def test_a_matched_place_is_still_geocoded_by_nominatim() -> None:
    places, _ = photon(features(US_FEATURE))
    nominatim = Scripted(httpx.Response(200, json=NOMINATIM_DENVER))
    result = checked(places, nominatim).geocode("Denver, CO")
    assert (result.lat, result.lon) == (39.74, -104.99)
    assert len(nominatim.requests) == 1


def test_place_search_failure_falls_back_to_nominatim() -> None:
    places, transport = photon(httpx.Response(429), httpx.Response(503), httpx.Response(503))
    nominatim = Scripted(httpx.Response(200, json=NOMINATIM_DENVER))
    assert checked(places, nominatim).geocode("Denver, CO").display_name == "Denver, Colorado"
    assert len(transport.requests) == 1  # 429 is not retried
    assert len(nominatim.requests) == 1


def test_text_too_short_for_the_place_search_goes_straight_to_nominatim() -> None:
    places, transport = photon()
    nominatim = Scripted(httpx.Response(200, json=[]))
    with pytest.raises(GeocodingNotFoundError):
        checked(places, nominatim).geocode("zz")
    assert transport.requests == []
    assert len(nominatim.requests) == 1


# --- Short labels ("City, ST") --------------------------------------------------------------


def result(name: str, addresstype: str, **address: str) -> dict[str, object]:
    return {"name": name, "addresstype": addresstype, "address": address}


@pytest.mark.parametrize(
    ("item", "label"),
    [
        (
            result("Montauk", "census", census="Montauk", municipality="Town of East Hampton",
                   county="Suffolk County", state="New York", **{"ISO3166-2-lvl4": "US-NY"}),
            "Montauk, NY",
        ),
        (
            result("Chicago", "city", city="Chicago", state="Illinois",
                   **{"ISO3166-2-lvl4": "US-IL"}),
            "Chicago, IL",
        ),
        (
            # A village inside a larger New York "town": the town is not named.
            result("Sag Harbor", "village", village="Sag Harbor", town="Southampton",
                   state="New York", **{"ISO3166-2-lvl4": "US-NY"}),
            "Sag Harbor, NY",
        ),
        (
            result("White House", "office", house_number="1600",
                   road="Pennsylvania Avenue Northwest", city="Washington",
                   state="District of Columbia", **{"ISO3166-2-lvl4": "US-DC"}),
            "White House, Washington, DC",
        ),
        (
            result("", "building", house_number="1701", road="Wynkoop Street", city="Denver",
                   state="Colorado", **{"ISO3166-2-lvl4": "US-CO"}),
            "1701 Wynkoop Street, Denver, CO",
        ),
        (
            # No state code: the state's own name is better than none.
            result("Joplin", "city", city="Joplin", state="Missouri"),
            "Joplin, Missouri",
        ),
    ],
)  # fmt: skip
def test_short_label(item: dict[str, object], label: str) -> None:
    assert short_label(item) == label


def test_no_label_without_address_details() -> None:
    assert short_label({"name": "Denver", "display_name": "Denver, Colorado, United States"}) == ""
    assert short_label(result("", "road")) == ""
