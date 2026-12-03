import httpx
import pytest

from routing.clients.base import (
    DEFAULT_USER_AGENT,
    GeocodingNotFoundError,
    InvalidResponseError,
)
from routing.clients.fixtures import FixtureTransport
from routing.clients.geocoding_api import NominatimClient, normalize_query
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


def test_sends_an_identifying_user_agent_and_minimal_params() -> None:
    client, transport, _ = make()
    client.geocode("Chicago, IL")
    assert isinstance(transport, FixtureTransport)
    request = transport.requests[0]
    assert request.headers["User-Agent"] == DEFAULT_USER_AGENT
    assert "python-httpx" not in request.headers["User-Agent"]
    assert request.url.params["format"] == "jsonv2"
    assert request.url.params["limit"] == "1"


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
