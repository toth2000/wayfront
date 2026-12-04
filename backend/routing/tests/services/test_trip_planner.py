from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta

import pytest

from routing.clients.base import GeocodingNotFoundError, LatLon, WeatherServiceBusyError
from routing.clients.geocoding_api import GeocodeResult
from routing.clients.routing_api import Route
from routing.domain.checkpoints import METERS_PER_MILE
from routing.domain.models import RouteGeometry, WeatherSample
from routing.services.trip_planner import TripInputError, TripPlanner, TripRequest

DEPARTURE = datetime(2026, 12, 4, 15, 0, tzinfo=UTC)
PLACES = {
    "a": GeocodeResult(40.0, -100.0, "Place A"),
    "b": GeocodeResult(40.0, -98.0, "Place B"),
    "near a": GeocodeResult(40.001, -100.001, "Next door to A"),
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
