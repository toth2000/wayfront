import itertools
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from routing.clients.base import GeocodingNotFoundError, LatLon, WeatherServiceBusyError
from routing.clients.geocoding_api import GeocodeResult
from routing.clients.routing_api import Route
from routing.domain.checkpoints import METERS_PER_MILE
from routing.domain.models import RiskLevel, RouteGeometry, WeatherSample
from routing.services.trip_planner import PickedPlace, TripInputError, TripPlanner, TripRequest

DEPARTURE = datetime(2026, 12, 4, 15, 0, tzinfo=UTC)
PLACES = {
    "a": GeocodeResult(40.0, -100.0, "Place A"),
    "b": GeocodeResult(40.0, -98.0, "Place B"),
    "near a": GeocodeResult(40.001, -100.001, "Next door to A"),
    "anchorage": GeocodeResult(
        61.22,
        -149.9,
        "Anchorage, Municipality of Anchorage, Alaska, United States",
        "Anchorage, AK",
    ),
    "montauk": GeocodeResult(
        40.0, -98.0, "Montauk, Suffolk County, New York, United States", "Montauk, NY"
    ),
    "montauk again": GeocodeResult(
        40.001, -98.001, "Montauk, Suffolk County, New York, United States", "Montauk, NY"
    ),
}


def straight_route(
    miles: float, hours: float, *, lat: float = 40.0, synthetic: bool = False
) -> Route:
    n = 20
    dist = miles * METERS_PER_MILE / n
    dur = hours * 3600 / n
    coords = tuple((-100.0 + 2.0 * i / n, lat) for i in range(n + 1))
    geometry = RouteGeometry(coords, (dist,) * n, (dur,) * n)
    return Route(geometry, dist * n, dur * n, synthetic=synthetic)


FAST = straight_route(100, 2.0)
SLOW = straight_route(110, 2.5, lat=40.2)
DETOUR = straight_route(120, 2.6, lat=39.8, synthetic=True)


class FakeGeocoder:
    def geocode(self, query: str) -> GeocodeResult:
        key = query.strip().lower()
        if key not in PLACES:
            raise GeocodingNotFoundError("nominatim", query)
        return PLACES[key]


class FakeRoutes:
    def __init__(self, routes: list[Route]) -> None:
        self.routes = routes
        self.deadlines: list[float | None] = []

    def find_routes(
        self, origin: LatLon, destination: LatLon, *, deadline: float | None = None
    ) -> list[Route]:
        self.deadlines.append(deadline)
        return self.routes


class FakeWeather:
    def __init__(self, make: Callable[[float, float, datetime], WeatherSample | None]) -> None:
        self.make = make
        self.calls = 0

    def samples_at(
        self, queries: Sequence[tuple[float, float, datetime]]
    ) -> list[WeatherSample | None]:
        self.calls += 1
        return [self.make(lat, lon, eta) for lat, lon, eta in queries]


def calm(_lat: float, _lon: float, eta: datetime) -> WeatherSample:
    return WeatherSample(eta, 5.0, 9.0, 0.0, 0.0)


def request(**overrides: object) -> TripRequest:
    values: dict[str, object] = {
        "origin": "A",
        "destination": "B",
        "departure": DEPARTURE,
        "load_lbs": 35_000.0,
        "interval_miles": 25,
    }
    values.update(overrides)
    return TripRequest(**values)  # type: ignore[arg-type]


def planner(
    routes: list[Route],
    weather: Callable[[float, float, datetime], WeatherSample | None] = calm,
    **kwargs: object,
) -> TripPlanner:
    return TripPlanner(FakeGeocoder(), FakeRoutes(routes), FakeWeather(weather), **kwargs)  # type: ignore[arg-type]


def test_calm_weather_picks_the_fastest_route() -> None:
    plan = planner([SLOW, FAST, DETOUR]).plan(request())
    assert [r.id for r in plan.routes] == ["A", "B", "C"]
    assert plan.recommended_route_id == "B"
    assert plan.origin.name == "Place A" and plan.destination.name == "Place B"
    assert set(plan.timings_ms) == {"geocode", "routes", "checkpoints", "weather", "score", "total"}
    # Fakes make no HTTP calls, but every service is still listed.
    assert plan.external_calls == {
        "nominatim": 0,
        "osrm": 0,
        "open_meteo": 0,
        "weather_cache_hits": 0,
        "weather_cache_misses": 0,
    }
    assert plan.fastest_route_id == "B"


@pytest.mark.parametrize("field", ["origin", "destination"])
def test_typed_place_outside_the_contiguous_us_is_rejected_before_routing(field: str) -> None:
    routes = FakeRoutes([FAST])
    trip = TripPlanner(FakeGeocoder(), routes, FakeWeather(calm))
    with pytest.raises(TripInputError) as exc:
        trip.plan(request(**{field: "Anchorage"}))
    assert str(exc.value) == "Anchorage, AK is outside the contiguous United States."
    assert exc.value.field == field
    assert routes.deadlines == []


def test_all_routes_share_one_weather_lookup() -> None:
    weather = FakeWeather(calm)
    TripPlanner(FakeGeocoder(), FakeRoutes([FAST, SLOW, DETOUR]), weather).plan(request())
    assert weather.calls == 1


def test_truck_factor_scales_duration_and_etas() -> None:
    plan = planner([FAST], duration_factor=1.5).plan(request())
    route = plan.routes[0]
    assert route.duration_s == pytest.approx(2.0 * 3600 * 1.5)
    assert route.eta_arrival == DEPARTURE + timedelta(hours=3)
    assert route.checkpoints[1].checkpoint.eta == DEPARTURE + timedelta(hours=0.75)


def test_storm_on_the_fast_route_recommends_the_slower_one() -> None:
    def storm_south(lat: float, _lon: float, eta: datetime) -> WeatherSample:
        return WeatherSample(eta, 48.0 if lat < 40.1 else 5.0, None, 0.0, 0.0)

    # FAST (lat 40.0) and DETOUR (39.8) have 48 mph wind: No Travel above 30,000 lb.
    plan = planner([FAST, SLOW, DETOUR], storm_south).plan(request())
    assert plan.recommended_route_id == "B"
    assert plan.routes[0].risk.blocked
    assert "avoids the No Travel conditions" in plan.reasons[0]


def test_fewer_than_three_routes_is_a_warning() -> None:
    plan = planner([FAST]).plan(request())
    assert len(plan.routes) == 1
    assert any("Only 1 distinct route" in w for w in plan.warnings)


def test_synthetic_routes_are_flagged() -> None:
    plan = planner([FAST, SLOW, DETOUR]).plan(request())
    assert any(w.startswith("Route C was found by routing through a detour") for w in plan.warnings)


def test_heavy_load_warns_but_still_plans() -> None:
    plan = planner([FAST]).plan(request(load_lbs=85_000.0))
    assert any("80,000 lb" in w for w in plan.warnings)
    assert plan.recommended_route_id == "A"


def test_legal_load_has_no_load_warning() -> None:
    plan = planner([FAST]).plan(request(load_lbs=80_000.0))
    assert not any("80,000 lb" in w for w in plan.warnings)


def test_eta_beyond_the_forecast_is_unknown_and_warned() -> None:
    horizon = DEPARTURE + timedelta(hours=1)

    def short_forecast(lat: float, lon: float, eta: datetime) -> WeatherSample | None:
        return calm(lat, lon, eta) if eta <= horizon else None

    plan = planner([FAST]).plan(request())
    assert plan.routes[0].risk.unknown_miles == 0
    plan = planner([FAST], short_forecast).plan(request())
    risk = plan.routes[0].risk
    assert risk.unknown_checkpoints > 0 and risk.unknown_miles > 0
    assert any("beyond the forecast horizon" in w for w in plan.warnings)


def test_same_place_is_an_input_error() -> None:
    with pytest.raises(TripInputError) as info:
        planner([FAST]).plan(request(destination="near a"))
    assert info.value.field == "destination"


def test_unknown_place_propagates() -> None:
    with pytest.raises(GeocodingNotFoundError):
        planner([FAST]).plan(request(origin="nowhere"))


def test_weather_busy_fails_the_whole_plan() -> None:
    def busy(_lat: float, _lon: float, _eta: datetime) -> WeatherSample:
        raise WeatherServiceBusyError()

    with pytest.raises(WeatherServiceBusyError):
        planner([FAST], busy).plan(request())


def test_routing_gets_a_deadline_inside_the_budget() -> None:
    routes = FakeRoutes([FAST])
    clock = iter([100.0])
    TripPlanner(
        FakeGeocoder(),
        routes,
        FakeWeather(calm),
        routing_budget_s=7.0,
        monotonic=lambda: next(clock),
    ).plan(request())
    assert routes.deadlines == [107.0]


def test_corridor_covers_every_route_with_a_buffer() -> None:
    plan = planner([FAST, SLOW, DETOUR]).plan(request())
    box = plan.corridor_bbox
    assert box.south < 39.8 - 0.3 and box.north > 40.2 + 0.3
    assert box.west < -100.0 and box.east > -98.0


# --- Risk segments on the display line ------------------------------------------------------


def stormy_after_mile_40(lat: float, lon: float, eta: datetime) -> WeatherSample:
    wind = 50.0 if lon > -100.0 + 2.0 * 0.4 else 5.0
    return WeatherSample(eta, wind, None, 0.0, 0.0)


def test_risk_segments_follow_the_checkpoints() -> None:
    plan = planner([FAST], stormy_after_mile_40).plan(request())
    route = plan.routes[0]
    cps = route.checkpoints
    segments = route.risk_segments
    assert len(segments) == len(cps) - 1
    assert segments[0].start_index == 0
    assert segments[-1].end_index == len(route.display_coords) - 1
    for seg, nxt in itertools.pairwise(segments):
        assert seg.end_index == nxt.start_index
    for seg, a, b in zip(segments, cps, cps[1:], strict=False):
        assert seg.level == max(a.level, b.level)  # type: ignore[type-var]
        lon, lat = route.display_coords[seg.start_index]
        assert (lon, lat) == (round(a.checkpoint.lon, 5), round(a.checkpoint.lat, 5))
    assert [s.level for s in segments] == [
        RiskLevel.LOW,
        RiskLevel.NO_TRAVEL,
        RiskLevel.NO_TRAVEL,
        RiskLevel.NO_TRAVEL,
    ]


def test_risk_segment_touching_an_unknown_checkpoint_has_no_level() -> None:
    def no_forecast_at_the_end(lat: float, lon: float, eta: datetime) -> WeatherSample | None:
        return None if lon > -98.1 else calm(lat, lon, eta)

    route = planner([FAST], no_forecast_at_the_end).plan(request()).routes[0]
    assert route.risk_segments[-1].level is None
    assert all(s.level is RiskLevel.LOW for s in route.risk_segments[:-1])


# --- Departure in the origin's local time ---------------------------------------------------

NOW = datetime(2026, 12, 4, 15, 0, tzinfo=UTC)


def local_planner(zone: str | None, now: datetime = NOW) -> TripPlanner:
    return planner(
        [FAST],
        timezone_of=lambda _lat, _lon: None if zone is None else ZoneInfo(zone),
        now=lambda: now,
    )


def local_request(wall: str) -> TripRequest:
    return request(departure=None, departure_local=datetime.fromisoformat(wall))


def test_local_departure_is_read_in_the_origin_zone() -> None:
    plan = local_planner("America/Denver").plan(local_request("2026-12-04T14:00"))
    assert plan.origin_timezone == "America/Denver"
    assert plan.departure.isoformat() == "2026-12-04T14:00:00-07:00"
    assert plan.routes[0].checkpoints[0].checkpoint.eta == datetime(2026, 12, 4, 21, tzinfo=UTC)


def test_window_is_checked_after_localizing() -> None:
    # 14:30 is still ahead in New York (19:30 UTC) but already past in Tokyo (05:30 UTC).
    wall = "2026-12-04T14:30"
    local_planner("America/New_York").plan(local_request(wall))
    with pytest.raises(TripInputError, match=r"in the past\. Read as 2026-12-04 14:30 JST") as err:
        local_planner("Asia/Tokyo").plan(local_request(wall))
    assert err.value.field == "departure_local"


def test_local_departure_more_than_7_days_ahead_is_refused() -> None:
    with pytest.raises(TripInputError, match="within 7 days"):
        local_planner("America/Denver").plan(local_request("2026-12-11T09:00"))


def test_local_departure_in_a_dst_gap_is_refused() -> None:
    spring = datetime(2027, 3, 13, 12, tzinfo=UTC)
    with pytest.raises(TripInputError, match="does not exist in America/Denver") as err:
        local_planner("America/Denver", spring).plan(local_request("2027-03-14T02:30"))
    assert err.value.field == "departure_local"


def test_repeated_local_departure_uses_the_first_occurrence() -> None:
    autumn = datetime(2027, 11, 6, 12, tzinfo=UTC)
    plan = local_planner("America/Chicago", autumn).plan(local_request("2027-11-07T01:30"))
    assert plan.departure.isoformat() == "2027-11-07T01:30:00-05:00"


def test_aware_departure_is_shown_in_the_origin_zone() -> None:
    plan = local_planner("America/Chicago").plan(request())
    assert plan.departure.isoformat() == "2026-12-04T09:00:00-06:00"


def test_unknown_origin_zone_falls_back_to_utc_with_a_warning() -> None:
    plan = local_planner(None).plan(local_request("2026-12-04T16:00"))
    assert plan.origin_timezone == "UTC"
    assert plan.departure == datetime(2026, 12, 4, 16, tzinfo=UTC)
    assert "time zone is unknown" in plan.warnings[0]


def test_request_needs_exactly_one_departure() -> None:
    with pytest.raises(ValueError, match="exactly one"):
        request(departure_local=datetime(2026, 12, 4, 14))
    with pytest.raises(ValueError, match="exactly one"):
        request(departure=None)


def test_picked_places_are_not_geocoded() -> None:
    class NoGeocoder:
        def geocode(self, query: str) -> GeocodeResult:
            raise AssertionError(f"geocoded {query!r}")

    picked_a = PickedPlace("A-ville, CO", 40.0, -100.0)
    picked_b = PickedPlace("B-town, NE", 40.0, -98.0)
    plan = TripPlanner(NoGeocoder(), FakeRoutes([FAST]), FakeWeather(calm)).plan(
        request(origin=picked_a, destination=picked_b)
    )
    assert (plan.origin.name, plan.origin.lat, plan.origin.lon) == ("A-ville, CO", 40.0, -100.0)
    assert plan.destination.query == "B-town, NE"


def test_picked_origin_with_typed_destination_geocodes_only_the_text() -> None:
    seen: list[str] = []

    class Recording(FakeGeocoder):
        def geocode(self, query: str) -> GeocodeResult:
            seen.append(query)
            return super().geocode(query)

    TripPlanner(Recording(), FakeRoutes([FAST]), FakeWeather(calm)).plan(
        request(origin=PickedPlace("A-ville, CO", 40.0, -100.0))
    )
    assert seen == ["B"]


def test_picked_places_at_the_same_spot_are_an_input_error() -> None:
    a = PickedPlace("Here", 40.0, -100.0)
    b = PickedPlace("Also here", 40.001, -100.001)
    with pytest.raises(TripInputError, match="same place"):
        planner([FAST]).plan(request(origin=a, destination=b))


def test_typed_places_are_named_city_and_state_in_messages() -> None:
    with pytest.raises(TripInputError) as exc:
        planner([FAST]).plan(request(origin="Montauk", destination="Montauk again"))
    assert str(exc.value) == "Origin and destination are the same place (Montauk, NY)."


def test_typed_destination_is_named_city_and_state_in_reasons() -> None:
    def gale_at_montauk(lat: float, lon: float, eta: datetime) -> WeatherSample:
        wind = 47.0 if lon > -98.01 else 5.0
        return WeatherSample(eta, wind, None, 0.0, 0.0)

    plan = planner([FAST, SLOW], gale_at_montauk).plan(request(destination="Montauk"))
    assert plan.reasons[0].startswith("Montauk, NY itself has No Travel conditions")
    # The full name is kept for the map.
    assert plan.destination.name == "Montauk, Suffolk County, New York, United States"


def test_a_result_without_a_short_label_is_named_by_its_full_name() -> None:
    with pytest.raises(TripInputError) as exc:
        planner([FAST]).plan(request(origin="A", destination="Near A"))
    assert str(exc.value) == "Origin and destination are the same place (Place A)."
