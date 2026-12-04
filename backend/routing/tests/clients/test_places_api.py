from typing import Any

import httpx
import pytest

from routing.clients.base import DEFAULT_USER_AGENT, InvalidResponseError, UpstreamError
from routing.clients.fixtures import FixtureTransport
from routing.clients.places_api import PhotonClient, parse_suggestions
from routing.services.geometry import CONTINENTAL_US
from routing.tests.clients.helpers import CountingLimiter, Scripted, load_fixture, no_sleep


def make(
    transport: httpx.BaseTransport | None = None,
) -> tuple[PhotonClient, httpx.BaseTransport, CountingLimiter]:
    transport = transport or FixtureTransport()
    limiter = CountingLimiter()
    client = PhotonClient(
        transport=transport,
        limiter=limiter,  # type: ignore[arg-type]
        search_box=CONTINENTAL_US,
        sleep=no_sleep,
    )
    return client, transport, limiter


def feature(**props: Any) -> dict[str, Any]:
    props.setdefault("countrycode", "US")
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [-104.99, 39.74]},
        "properties": props,
    }


def collection(*features: dict[str, Any]) -> dict[str, Any]:
    return {"type": "FeatureCollection", "features": list(features)}


def test_recorded_suggestions_are_us_places_with_short_labels() -> None:
    client, _, _ = make()
    labels = [s.label for s in client.suggest("den", limit=10)]
    assert labels[:4] == ["Denver, CO", "Denton, TX", "Denison, TX", "Denison, IA"]
    denver = client.suggest("den", limit=1)[0]
    assert (denver.name, denver.state) == ("Denver", "CO")
    assert denver.lat == pytest.approx(39.74, abs=0.01)


def test_results_outside_the_us_are_dropped() -> None:
    body = load_fixture("photon/chi_01.json")["body"]
    countries = {f["properties"]["countrycode"] for f in body["features"]}
    assert {"MX", "CA"} <= countries  # the recorded answer does include them
    labels = [s.label for s in parse_suggestions(body)]
    assert not any(name in label for label in labels for name in ("Chihuahua City", "Chilliwack"))


def test_towns_rank_above_townships_and_natural_features() -> None:
    labels = [s.label for s in parse_suggestions(load_fixture("photon/den_01.json")["body"])]
    assert labels.index("Denver, IA") < labels.index("Denver Township, MI")
    chi = [s.label for s in parse_suggestions(load_fixture("photon/chi_01.json")["body"])]
    assert chi[-1] == "Chihuahuan Desert, NM"


@pytest.mark.parametrize(
    ("props", "label"),
    [
        ({"type": "city", "name": "Denver", "state": "Colorado"}, "Denver, CO"),
        (
            {"type": "house", "housenumber": "123", "street": "Main St", "city": "Denver",
             "state": "Colorado"},
            "123 Main St, Denver, CO",
        ),
        (
            {"type": "house", "name": "Denver International Airport", "housenumber": "8500",
             "street": "Peña Blvd", "city": "Denver", "state": "Colorado"},
            "Denver International Airport, Denver, CO",
        ),
        ({"type": "street", "name": "Colfax Ave", "city": "Denver", "state": "Colorado"},
         "Colfax Ave, Denver, CO"),
        ({"type": "locality", "name": "Chinatown", "city": "New York", "state": "New York"},
         "Chinatown, New York, NY"),
        ({"type": "city", "name": "Washington", "state": "District of Columbia"},
         "Washington, DC"),
    ],
)  # fmt: skip
def test_labels(props: dict[str, Any], label: str) -> None:
    assert [s.label for s in parse_suggestions(collection(feature(**props)))] == [label]


@pytest.mark.parametrize(
    "props",
    [
        {"type": "state", "name": "Colorado", "state": "Colorado"},
        {"type": "country", "name": "United States"},
        {"type": "county", "name": "Denver County", "state": "Colorado"},
        {"type": "house", "housenumber": "12"},  # no street, no name
        {"type": "city", "name": "Toronto", "countrycode": "CA"},
    ],
)
def test_states_countries_counties_and_unusable_results_are_dropped(props: dict[str, Any]) -> None:
    assert parse_suggestions(collection(feature(**props))) == []


def test_duplicate_labels_are_merged() -> None:
    twins = collection(
        feature(type="city", name="Denver Township", state="Michigan"),
        feature(type="city", name="Denver Township", state="Michigan"),
    )
    assert len(parse_suggestions(twins)) == 1


def test_request_identifies_the_app_and_limits_the_search_to_the_us() -> None:
    client, transport, _ = make()
    client.suggest("chi")
    assert isinstance(transport, FixtureTransport)
    request = transport.requests[0]
    assert request.headers["User-Agent"] == DEFAULT_USER_AGENT
    params = request.url.params
    assert params["bbox"] == "-125,24.3,-66.8,49.5"
    assert "state" not in params.get_list("layer")
    assert "country" not in params.get_list("layer")


def test_cache_is_keyed_by_the_normalized_query_and_serves_any_limit() -> None:
    client, transport, limiter = make()
    client.suggest("den", limit=6)
    assert len(client.suggest("  DEN ", limit=3)) == 3
    assert len(client.suggest("den", limit=10)) == 10
    assert isinstance(transport, FixtureTransport)
    assert len(transport.requests) == 1
    assert limiter.acquired == 1


@pytest.mark.parametrize(("query", "limit"), [("de", 6), ("x" * 201, 6), ("den", 0), ("den", 11)])
def test_bad_queries_are_refused_before_any_call(query: str, limit: int) -> None:
    client, transport, _ = make()
    with pytest.raises(ValueError):
        client.suggest(query, limit)
    assert isinstance(transport, FixtureTransport) and transport.requests == []


def test_one_retry_then_a_typed_error() -> None:
    ok = httpx.Response(200, json=collection(feature(type="city", name="Denver", state="Colorado")))
    client, _, _ = make(Scripted(httpx.Response(502), ok))
    assert client.suggest("denver")[0].label == "Denver, CO"

    failing = Scripted(httpx.Response(502), httpx.Response(503), httpx.Response(200))
    client, _, _ = make(failing)
    with pytest.raises(UpstreamError):
        client.suggest("denver")
    assert len(failing.requests) == 2


def test_unexpected_answers_are_invalid_responses() -> None:
    client, _, _ = make(Scripted(httpx.Response(200, json=[1, 2])))
    with pytest.raises(InvalidResponseError):
        client.suggest("denver")
