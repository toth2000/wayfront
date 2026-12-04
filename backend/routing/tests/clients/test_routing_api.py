import itertools
import math
from collections.abc import Callable, Sequence

import httpx
import pytest

from routing.clients.base import (
    InvalidResponseError,
    LatLon,
    NoRouteError,
    RateLimitedError,
    UpstreamError,
)
from routing.clients.fixtures import FixtureTransport
from routing.clients.routing_api import (
    MapboxProvider,
    OSRMProvider,
    Route,
    RouteFinder,
    offset_waypoints,
    overlap_fraction,
    parse_directions,
)
from routing.domain.checkpoints import METERS_PER_MILE
from routing.domain.models import RouteGeometry
from routing.tests.clients.helpers import (
    DESTINATION,
    ORIGIN,
    TRIP,
    CountingLimiter,
    Scripted,
    load_fixture,
    no_sleep,
)

M_PER_DEG = math.pi * 6_371_008.8 / 180


def osrm(transport: httpx.BaseTransport | None = None) -> OSRMProvider:
    return OSRMProvider(transport=transport or FixtureTransport(), limiter=None, sleep=no_sleep)


def make_route(points: Sequence[tuple[float, float]], *, step: int = 50) -> Route:
    """A route through (lon, lat) corners, densified to ``step`` vertices per leg."""
    coords: list[tuple[float, float]] = [points[0]]
    for (lon0, lat0), (lon1, lat1) in itertools.pairwise(points):
        coords += [
            (lon0 + (lon1 - lon0) * k / step, lat0 + (lat1 - lat0) * k / step)
            for k in range(1, step + 1)
        ]
    dists = tuple(
        math.hypot((b[0] - a[0]) * math.cos(math.radians(a[1])), b[1] - a[1]) * M_PER_DEG
        for a, b in itertools.pairwise(coords)
    )
    geometry = RouteGeometry(
        coordinates=tuple(coords), distances_m=dists, durations_s=tuple(d / 25 for d in dists)
    )
    return Route(geometry=geometry, distance_m=sum(dists), duration_s=sum(dists) / 25)


MAIN = make_route([(-100.0, 40.0), (-99.0, 40.0)])
NORTH = make_route([(-100.0, 40.0), (-99.5, 40.3), (-99.0, 40.0)])
SOUTH = make_route([(-100.0, 40.0), (-99.5, 39.7), (-99.0, 40.0)])
FAR_SOUTH = make_route([(-100.0, 40.0), (-99.5, 39.5), (-99.0, 40.0)])
# Leaves the main road for ~2 km: >90% shared, so a duplicate.
TINY_DETOUR = make_route(
    [(-100.0, 40.0), (-99.51, 40.0), (-99.5, 40.01), (-99.49, 40.0), (-99.0, 40.0)]
)


class FakeProvider:
    name = "fake"

    def __init__(
        self, direct: list[Route], via: Callable[[LatLon], Route | Exception] | None = None
    ) -> None:
        self.direct = direct
        self.via = via
        self.calls: list[list[LatLon]] = []

    def fetch_routes(self, waypoints: Sequence[LatLon], *, alternatives: int = 0) -> list[Route]:
        self.calls.append(list(waypoints))
        if len(waypoints) == 2:
            return self.direct
        assert self.via is not None
        result = self.via(waypoints[1])
        if isinstance(result, Exception):
            raise result
        return [result]


# --- Parsing recorded OSRM responses ------------------------------------------------------


def test_recorded_osrm_response_parses_into_consistent_geometry() -> None:
    body = load_fixture("osrm/denver_chicago_01.json")["body"]
    routes = parse_directions(body, "osrm")
    assert len(routes) == 2  # OSRM gave only 2 of the 3 alternatives we asked for
    for route, raw in zip(routes, body["routes"], strict=True):
        g = route.geometry
        assert len(g.coordinates) == len(g.distances_m) + 1
        assert route.distance_m == pytest.approx(raw["distance"], abs=1)
        # Segment durations are rescaled so they add up to the route's duration (turn costs).
        assert sum(g.durations_s) == pytest.approx(raw["duration"], abs=0.01)
        assert route.duration_s == pytest.approx(raw["duration"], abs=0.01)
        assert not route.synthetic


def test_multi_leg_route_is_concatenated_without_a_duplicate_joint() -> None:
    body = load_fixture("osrm/denver_chicago_02.json")["body"]
    (route,) = parse_directions(body, "osrm")
    legs = body["routes"][0]["legs"]
    assert len(legs) == 2
    assert len(route.geometry.distances_m) == sum(
        len(leg["annotation"]["distance"]) for leg in legs
    )
    assert len(route.geometry.coordinates) == len(route.geometry.distances_m) + 1
    joint = len(legs[0]["annotation"]["distance"])
    coords = route.geometry.coordinates
    assert coords[joint - 1] != coords[joint] != coords[joint + 1]


def test_legs_that_each_repeat_their_start_vertex_are_merged() -> None:
    body = {
        "code": "Ok",
        "routes": [
            {
                "geometry": {"coordinates": [[0, 0], [1, 0], [1, 0], [2, 0]]},
                "legs": [
                    {"annotation": {"distance": [10.0], "duration": [1.0]}},
                    {"annotation": {"distance": [20.0], "duration": [2.0]}},
                ],
                "distance": 30.0,
                "duration": 3.0,
            }
        ],
    }
    (route,) = parse_directions(body, "osrm")
    assert route.geometry.coordinates == ((0.0, 0.0), (1.0, 0.0), (2.0, 0.0))
    assert route.geometry.distances_m == (10.0, 20.0)


def test_coordinate_count_mismatch_is_an_invalid_response() -> None:
    body = {
        "code": "Ok",
        "routes": [
            {
                "geometry": {"coordinates": [[0, 0], [1, 0]]},
                "legs": [{"annotation": {"distance": [1.0, 2.0], "duration": [1.0, 2.0]}}],
            }
        ],
    }
    with pytest.raises(InvalidResponseError):
        parse_directions(body, "osrm")


def zero_length_route() -> dict[str, object]:
    # Both ends snapped to the same road node.
    return {
        "geometry": {"coordinates": [[-104.9, 39.7], [-104.9, 39.7]]},
        "legs": [{"annotation": {"distance": [0.0], "duration": [0.0]}}],
        "distance": 0.0,
        "duration": 0.0,
    }


def test_zero_length_route_is_no_route() -> None:
    body = {"code": "Ok", "routes": [zero_length_route()]}
    with pytest.raises(NoRouteError, match="zero length"):
        parse_directions(body, "osrm")


def test_zero_length_alternative_is_dropped() -> None:
    usable = load_fixture("osrm/denver_chicago_02.json")["body"]["routes"][0]
    body = {"code": "Ok", "routes": [zero_length_route(), usable]}
    (route,) = parse_directions(body, "osrm")
    assert route.distance_m > 0


@pytest.mark.parametrize("code", ["NoRoute", "NoSegment"])
def test_no_route_codes_raise_no_route(code: str) -> None:
    transport = Scripted(httpx.Response(400, json={"code": code, "message": "Impossible route"}))
    with pytest.raises(NoRouteError):
        osrm(transport).fetch_routes([ORIGIN, DESTINATION])


def test_other_error_codes_raise_invalid_response() -> None:
    transport = Scripted(httpx.Response(400, json={"code": "InvalidQuery", "message": "bad"}))
    with pytest.raises(InvalidResponseError, match="InvalidQuery"):
        osrm(transport).fetch_routes([ORIGIN, DESTINATION])


def test_osrm_request_asks_for_alternatives_full_geojson_and_annotations() -> None:
    transport = FixtureTransport()
    osrm(transport).fetch_routes([ORIGIN, DESTINATION], alternatives=3)
    params = transport.requests[0].url.params
    assert params["alternatives"] == "3"
    assert params["overview"] == "full"
    assert params["geometries"] == "geojson"
    assert params["annotations"] == "distance,duration"
    assert transport.requests[0].url.path.startswith("/route/v1/driving/")


def test_osrm_calls_go_through_the_rate_limiter() -> None:
    limiter = CountingLimiter()
    provider = OSRMProvider(transport=FixtureTransport(), limiter=limiter, sleep=no_sleep)
    RouteFinder(provider).find_routes(ORIGIN, DESTINATION)
    assert limiter.acquired == 2


# --- RouteFinder on the recorded trip -----------------------------------------------------


def test_recorded_trip_yields_two_osrm_routes_plus_one_synthetic() -> None:
    transport = FixtureTransport()
    routes = RouteFinder(osrm(transport)).find_routes(ORIGIN, DESTINATION)

    assert [r.synthetic for r in routes] == [False, False, True]
    assert routes[0].via is None and routes[2].via is not None
    # The first offset (8% of the length, left of travel) already gave a distinct route.
    assert len(transport.requests) == 2
    assert transport.requests[1].url.params["alternatives"] == "false"
    for i in range(3):
        for j in range(i + 1, 3):
            assert overlap_fraction(routes[i].geometry, routes[j].geometry) <= 0.90
    miles = [round(r.distance_m / METERS_PER_MILE, 1) for r in routes]
    assert miles == [r["distance_mi"] for r in TRIP["routes"]]


# --- RouteFinder fallback logic -----------------------------------------------------------


def test_three_provider_routes_need_no_synthetic_calls() -> None:
    provider = FakeProvider([MAIN, NORTH, SOUTH])
    routes = RouteFinder(provider).find_routes(ORIGIN, DESTINATION)
    assert routes == [MAIN, NORTH, SOUTH]
    assert len(provider.calls) == 1


def test_one_route_is_topped_up_with_synthetic_routes_on_both_sides() -> None:
    by_side = iter([NORTH, SOUTH])
    provider = FakeProvider([MAIN], via=lambda _via: next(by_side))
    routes = RouteFinder(provider).find_routes(ORIGIN, DESTINATION)
    assert [r.synthetic for r in routes] == [False, True, True]
    assert routes[1].via == provider.calls[1][1]
    assert routes[1].via is not None and routes[2].via is not None
    assert routes[1].via.lat != routes[2].via.lat  # opposite sides
    assert len(provider.calls) == 3


def test_near_duplicates_are_dropped_and_larger_offsets_tried() -> None:
    answers = iter([TINY_DETOUR, MAIN, NORTH, FAR_SOUTH])
    provider = FakeProvider([MAIN], via=lambda _via: next(answers))
    routes = RouteFinder(provider).find_routes(ORIGIN, DESTINATION)
    assert [r.geometry for r in routes] == [MAIN.geometry, NORTH.geometry, FAR_SOUTH.geometry]
    assert len(provider.calls) == 5  # direct + all four offsets


def test_provider_alternatives_are_deduped_too() -> None:
    provider = FakeProvider([MAIN, TINY_DETOUR], via=lambda _via: MAIN)
    routes = RouteFinder(provider).find_routes(ORIGIN, DESTINATION)
    assert routes == [MAIN]  # nothing distinct exists: return fewer and let the caller warn


def test_failed_synthetic_attempt_is_skipped() -> None:
    answers: list[Route | Exception] = [NoRouteError("osrm", "x"), NORTH, SOUTH]
    provider = FakeProvider([MAIN], via=lambda _via: answers.pop(0))
    routes = RouteFinder(provider).find_routes(ORIGIN, DESTINATION)
    assert [r.geometry for r in routes] == [MAIN.geometry, NORTH.geometry, SOUTH.geometry]


@pytest.mark.parametrize("error", [UpstreamError("osrm", "down"), RateLimitedError("osrm", "429")])
def test_struggling_service_stops_synthetic_attempts(error: Exception) -> None:
    provider = FakeProvider([MAIN], via=lambda _via: error)
    routes = RouteFinder(provider).find_routes(ORIGIN, DESTINATION)
    assert routes == [MAIN]
    assert len(provider.calls) == 2


def test_deadline_stops_synthetic_attempts() -> None:
    now = [0.0]

    def slow_answer(_via: LatLon) -> Route:
        now[0] += 5.0
        return NORTH

    provider = FakeProvider([MAIN], via=slow_answer)
    finder = RouteFinder(provider, clock=lambda: now[0])
    routes = finder.find_routes(ORIGIN, DESTINATION, deadline=4.0)
    assert [r.geometry for r in routes] == [MAIN.geometry, NORTH.geometry]
    assert len(provider.calls) == 2  # direct + one offset; the second offset is past the deadline


def test_no_deadline_by_default() -> None:
    by_side = iter([NORTH, SOUTH])
    provider = FakeProvider([MAIN], via=lambda _via: next(by_side))
    finder = RouteFinder(provider, clock=lambda: 1e12)
    assert len(finder.find_routes(ORIGIN, DESTINATION)) == 3


def test_no_direct_route_propagates() -> None:
    class NoRoute(FakeProvider):
        def fetch_routes(
            self, waypoints: Sequence[LatLon], *, alternatives: int = 0
        ) -> list[Route]:
            raise NoRouteError("osrm", "no route")

    with pytest.raises(NoRouteError):
        RouteFinder(NoRoute([])).find_routes(ORIGIN, DESTINATION)


# --- Geometry helpers ---------------------------------------------------------------------


def test_offset_waypoints_are_perpendicular_at_the_midpoint() -> None:
    eastward = make_route([(0.0, 0.0), (1.0, 0.0)])  # along the equator: 1 degree long
    points = offset_waypoints(eastward.geometry, (0.08, 0.15))
    expected = [0.08, -0.08, 0.15, -0.15]  # left of eastward travel is north
    assert [p.lat for p in points] == pytest.approx(expected, abs=1e-6)
    assert all(p.lon == pytest.approx(0.5, abs=1e-6) for p in points)


def test_offset_waypoints_follow_the_route_direction() -> None:
    northward = make_route([(0.0, 0.0), (0.0, 1.0)])
    left, right = offset_waypoints(northward.geometry, (0.1,))
    assert left.lon == pytest.approx(-0.1, abs=1e-3)  # left of northward travel is west
    assert right.lon == pytest.approx(0.1, abs=1e-3)
    assert left.lat == pytest.approx(0.5, abs=1e-6)


def test_overlap_fraction() -> None:
    assert overlap_fraction(MAIN.geometry, MAIN.geometry) == 1.0
    assert overlap_fraction(MAIN.geometry, TINY_DETOUR.geometry) > 0.9
    parallel = make_route([(-100.0, 40.05), (-99.0, 40.05)])  # 5.6 km north
    assert overlap_fraction(MAIN.geometry, parallel.geometry) == 0.0
    # Shares the first half only: about half of the longer route is shared.
    half = make_route([(-100.0, 40.0), (-99.5, 40.0), (-99.0, 40.4)])
    assert overlap_fraction(MAIN.geometry, half.geometry) == pytest.approx(0.45, abs=0.07)
    assert overlap_fraction(MAIN.geometry, half.geometry) == overlap_fraction(
        half.geometry, MAIN.geometry
    )


# --- Mapbox -------------------------------------------------------------------------------


def test_mapbox_uses_the_same_parser_and_keeps_the_token_out_of_errors() -> None:
    body = load_fixture("osrm/denver_chicago_01.json")["body"]  # same response shape
    transport = Scripted(
        httpx.Response(200, json=body),
        httpx.Response(401, json={"message": "Not Authorized - Invalid Token"}),
    )
    provider = MapboxProvider("pk.SECRET", transport=transport, sleep=no_sleep)

    routes = provider.fetch_routes([ORIGIN, DESTINATION], alternatives=3)
    assert len(routes) == 2
    request = transport.requests[0]
    assert request.url.path.startswith("/directions/v5/mapbox/driving/")
    assert request.url.params["alternatives"] == "true"
    assert request.url.params["access_token"] == "pk.SECRET"

    with pytest.raises(InvalidResponseError) as exc:
        provider.fetch_routes([ORIGIN, DESTINATION])
    assert "SECRET" not in str(exc.value)


def test_mapbox_requires_a_token() -> None:
    with pytest.raises(ValueError):
        MapboxProvider("")
