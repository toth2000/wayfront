import copy
from datetime import UTC, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest

from routing.clients.base import (
    InvalidResponseError,
    LatLon,
    UpstreamError,
    UpstreamTimeoutError,
    WeatherServiceBusyError,
)
from routing.clients.fixtures import FixtureTransport
from routing.clients.routing_api import OSRMProvider, RouteFinder
from routing.clients.weather_api import (
    EXPECTED_UNITS,
    OpenMeteoClient,
    nearest_hour,
    snap,
)
from routing.domain.checkpoints import build_checkpoints
from routing.tests.clients.helpers import (
    DEPARTURE,
    DESTINATION,
    ORIGIN,
    RECORDED_AT,
    TRIP,
    Scripted,
    SleepRecorder,
    handler_transport,
    load_fixture,
    no_sleep,
)

T0 = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
NOW = datetime(2026, 12, 4, 18, 0, tzinfo=UTC)


def client(transport: httpx.BaseTransport, **kwargs: Any) -> OpenMeteoClient:
    kwargs.setdefault("now", lambda: NOW)
    kwargs.setdefault("sleep", no_sleep)
    return OpenMeteoClient(transport=transport, **kwargs)


def location(hours: int = 3, start: datetime = T0, **overrides: list[Any]) -> dict[str, Any]:
    """One location entry in Open-Meteo's response format (hand-written for edge cases)."""
    hourly: dict[str, list[Any]] = {
        "time": [(start + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M") for i in range(hours)],
        "wind_speed_10m": [10.0] * hours,
        "wind_gusts_10m": [20.0] * hours,
        "rain": [0.05] * hours,
        "showers": [0.07] * hours,
        "snowfall": [0.0] * hours,
    }
    hourly.update(overrides)
    return {
        "latitude": 40.0,
        "longitude": -100.0,
        "hourly_units": dict(EXPECTED_UNITS),
        "hourly": hourly,
    }


def echo_locations(**overrides: list[Any]) -> tuple[httpx.MockTransport, list[httpx.Request]]:
    """Answers any request with one entry per requested location (object if just one)."""

    def respond(request: httpx.Request) -> httpx.Response:
        n = len(request.url.params["latitude"].split(","))
        start = datetime.fromisoformat(request.url.params["start_hour"]).replace(tzinfo=UTC)
        end = datetime.fromisoformat(request.url.params["end_hour"]).replace(tzinfo=UTC)
        hours = int((end - start) / timedelta(hours=1)) + 1
        items = [location(hours, start, **overrides) for _ in range(n)]
        return httpx.Response(200, json=items if n > 1 else items[0])

    return handler_transport(respond)


# --- The recorded trip --------------------------------------------------------------------


def recorded_queries() -> list[tuple[float, float, datetime]]:
    provider = OSRMProvider(transport=FixtureTransport(), limiter=None, sleep=no_sleep)
    routes = RouteFinder(provider).find_routes(ORIGIN, DESTINATION)
    return [
        (cp.lat, cp.lon, cp.eta)
        for route in routes
        for cp in build_checkpoints(route.geometry, TRIP["interval_miles"], DEPARTURE)
    ]


def test_recorded_trip_is_one_batched_call_for_deduped_cells() -> None:
    transport = FixtureTransport()
    weather = client(transport, now=lambda: RECORDED_AT)
    queries = recorded_queries()
    samples = weather.samples_at(queries)

    assert len(samples) == len(queries) == TRIP["weather_queries"]
    assert all(s is not None for s in samples)
    assert weather.calls == 1
    assert weather.locations_requested == TRIP["weather_locations"] < len(queries)
    for (_, _, eta), sample in zip(queries, samples, strict=True):
        assert sample is not None
        assert sample.forecast_hour == nearest_hour(eta)
        assert abs(sample.forecast_hour - eta) <= timedelta(minutes=30)

    params = transport.requests[0].url.params
    assert params["wind_speed_unit"] == "mph"
    assert params["precipitation_unit"] == "inch"
    assert params["timezone"] == "GMT"
    assert params["start_hour"] == DEPARTURE.strftime("%Y-%m-%dT%H:%M")
    assert "forecast_days" not in params


def test_recorded_values_map_rain_plus_showers_and_snowfall() -> None:
    raw = load_fixture("open_meteo/denver_chicago_50mi_01.json")
    lats = [float(x) for x in httpx.URL(raw["request"]["url"]).params["latitude"].split(",")]
    lons = [float(x) for x in httpx.URL(raw["request"]["url"]).params["longitude"].split(",")]
    weather = client(FixtureTransport(), now=lambda: RECORDED_AT)
    weather.samples_at(recorded_queries())

    # Pick the wettest (cell, hour) in the recording and read it back through the client.
    best = max(
        (
            (item["hourly"]["rain"][h] + item["hourly"]["showers"][h], i, h)
            for i, item in enumerate(raw["body"])
            for h in range(len(item["hourly"]["time"]))
        )
    )
    _, i, h = best
    item = raw["body"][i]
    hour = datetime.fromisoformat(item["hourly"]["time"][h]).replace(tzinfo=UTC)
    (sample,) = weather.samples_at([(lats[i], lons[i], hour)])
    assert sample is not None
    assert weather.calls == 1  # served from cache
    assert sample.rain_in_hr == pytest.approx(
        item["hourly"]["rain"][h] + item["hourly"]["showers"][h]
    )
    assert sample.rain_in_hr > item["hourly"]["rain"][h] or item["hourly"]["showers"][h] == 0
    assert sample.snow_in_hr == item["hourly"]["snowfall"][h]
    assert sample.wind_mph == item["hourly"]["wind_speed_10m"][h]
    assert sample.gust_mph == item["hourly"]["wind_gusts_10m"][h]


def test_single_location_answer_is_an_object_and_parses() -> None:
    raw = load_fixture("open_meteo/single_location_01.json")
    assert isinstance(raw["body"], dict)
    weather = client(FixtureTransport(), now=lambda: RECORDED_AT)
    series = weather.hourly([ORIGIN], DEPARTURE, DEPARTURE + timedelta(hours=2))
    (cell_series,) = series.values()
    assert list(cell_series) == [DEPARTURE + timedelta(hours=i) for i in range(3)]
    assert all(s is not None for s in cell_series.values())


# --- Units and response shape -------------------------------------------------------------


@pytest.mark.parametrize("var", sorted(EXPECTED_UNITS))
def test_a_changed_unit_fails_loudly(var: str) -> None:
    body = copy.deepcopy(load_fixture("open_meteo/single_location_01.json")["body"])
    body["hourly_units"][var] = "cm" if var == "snowfall" else "km/h"
    weather = client(Scripted(httpx.Response(200, json=body)))
    with pytest.raises(InvalidResponseError, match=var):
        weather.hourly([ORIGIN], T0, T0)


def test_location_count_mismatch_is_invalid() -> None:
    weather = client(Scripted(httpx.Response(200, json=[location(), location()])))
    with pytest.raises(InvalidResponseError, match="asked for 3"):
        weather.hourly([LatLon(40, -100), LatLon(41, -100), LatLon(42, -100)], T0, T0)


def test_null_values_make_that_hour_unknown_but_null_gust_does_not() -> None:
    transport, _ = echo_locations(
        wind_speed_10m=[10.0, None, 12.0],
        wind_gusts_10m=[None, 20.0, 20.0],
        snowfall=[0.0, 0.0, None],
    )
    series = client(transport).hourly([LatLon(40, -100)], T0, T0 + timedelta(hours=2))
    hours = list(series[LatLon(40.0, -100.0)].values())
    assert hours[0] is not None and hours[0].gust_mph is None
    assert hours[1] is None
    assert hours[2] is None


# --- Errors -------------------------------------------------------------------------------


def test_429_is_weather_service_busy_without_retry() -> None:
    transport = Scripted(httpx.Response(429, json={"error": True, "reason": "Too many"}))
    with pytest.raises(WeatherServiceBusyError, match="try again shortly"):
        client(transport).hourly([ORIGIN], T0, T0)
    assert len(transport.requests) == 1


def test_limit_exceeded_reason_is_weather_service_busy() -> None:
    reason = "Daily API request limit exceeded. Please try again tomorrow."
    transport = Scripted(httpx.Response(400, json={"error": True, "reason": reason}))
    with pytest.raises(WeatherServiceBusyError):
        client(transport).hourly([ORIGIN], T0, T0)


def test_other_400_is_invalid_response_with_the_reason() -> None:
    transport = Scripted(httpx.Response(400, json={"error": True, "reason": "Cannot parse"}))
    with pytest.raises(InvalidResponseError, match="Cannot parse"):
        client(transport).hourly([ORIGIN], T0, T0)


def test_server_errors_are_retried_with_backoff() -> None:
    sleep = SleepRecorder()
    ok = httpx.Response(200, json=location(1))
    transport = Scripted(httpx.Response(502), httpx.Response(503), ok)
    series = client(transport, sleep=sleep).hourly([ORIGIN], T0, T0)
    assert next(iter(series.values()))[T0] is not None
    assert sleep.calls == [0.5, 1.0]


def test_persistent_server_errors_raise_upstream_error() -> None:
    transport = Scripted(*(httpx.Response(500) for _ in range(3)))
    with pytest.raises(UpstreamError):
        client(transport).hourly([ORIGIN], T0, T0)
    assert len(transport.requests) == 3


def test_timeouts_raise_timeout_error() -> None:
    transport = Scripted(*(httpx.ReadTimeout("slow") for _ in range(3)))
    with pytest.raises(UpstreamTimeoutError):
        client(transport).hourly([ORIGIN], T0, T0)


def test_errors_are_not_cached() -> None:
    transport = Scripted(httpx.Response(429), httpx.Response(200, json=location(1)))
    weather = client(transport)
    with pytest.raises(WeatherServiceBusyError):
        weather.hourly([ORIGIN], T0, T0)
    assert next(iter(weather.hourly([ORIGIN], T0, T0).values()))[T0] is not None


# --- Quota protection: snapping, dedupe, cache, chunking ----------------------------------


def test_points_in_the_same_cell_are_fetched_once() -> None:
    transport, seen = echo_locations()
    weather = client(transport)
    samples = weather.samples_at([(40.01, -100.02, T0), (39.97, -99.96, T0), (40.3, -100.0, T0)])
    assert all(s is not None for s in samples)
    assert seen[0].url.params["latitude"] == "40.0,40.3"
    assert seen[0].url.params["longitude"] == "-100.0,-100.0"
    assert weather.locations_requested == 2


def test_cache_serves_repeats_and_only_new_cells_are_fetched() -> None:
    transport, seen = echo_locations()
    weather = client(transport)
    weather.hourly([LatLon(40, -100), LatLon(41, -100)], T0, T0 + timedelta(hours=5))
    weather.hourly([LatLon(40.04, -100.01)], T0 + timedelta(hours=1), T0 + timedelta(hours=3))
    assert len(seen) == 1  # sub-window of a cached cell: no call

    weather.hourly([LatLon(40, -100), LatLon(42, -100)], T0, T0 + timedelta(hours=5))
    assert len(seen) == 2
    assert seen[1].url.params["latitude"] == "42.0"


def test_many_cells_are_chunked_under_the_url_limit_and_all_answered() -> None:
    transport, seen = echo_locations()
    weather = client(transport, max_url_length=2000)
    points = [LatLon(30 + 0.1 * i, -100 - 0.1 * (i % 7)) for i in range(300)]
    series = weather.hourly(points, T0, T0)
    assert len(seen) > 1
    assert all(len(str(r.url)) <= 2000 for r in seen)
    requested = [lat for r in seen for lat in r.url.params["latitude"].split(",")]
    assert len(requested) == len({snap(p.lat, p.lon) for p in points}) == len(series)
    assert all(s[T0] is not None for s in series.values())


def test_default_chunk_size_fits_hundreds_of_points() -> None:
    transport, seen = echo_locations()
    points = [LatLon(30 + 0.1 * (i // 20), -120 + 0.1 * (i % 20)) for i in range(250)]
    client(transport).hourly(points, T0, T0)
    assert len(seen) <= 2
    assert all(len(str(r.url)) <= 4000 for r in seen)


# --- Horizon ------------------------------------------------------------------------------


def test_eta_beyond_the_horizon_is_unknown_without_a_call() -> None:
    transport, seen = echo_locations()
    weather = client(transport)
    far = NOW + timedelta(days=20)
    assert weather.samples_at([(40.0, -100.0, far)]) == [None]
    assert seen == []


def test_window_crossing_the_horizon_is_clamped() -> None:
    transport, seen = echo_locations()
    weather = client(transport)
    last = weather.last_forecast_hour()
    assert last == datetime(2026, 12, 19, 23, 0, tzinfo=UTC)  # today + 16 days - 1 h
    samples = weather.samples_at(
        [(40.0, -100.0, last - timedelta(hours=1)), (40.0, -100.0, last + timedelta(hours=2))]
    )
    assert seen[0].url.params["end_hour"] == last.strftime("%Y-%m-%dT%H:%M")
    assert samples[0] is not None
    assert samples[1] is None


# --- Time helpers -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("eta", "expected"),
    [
        (datetime(2026, 12, 5, 14, 0, tzinfo=UTC), datetime(2026, 12, 5, 14, tzinfo=UTC)),
        (datetime(2026, 12, 5, 14, 29, 59, tzinfo=UTC), datetime(2026, 12, 5, 14, tzinfo=UTC)),
        (datetime(2026, 12, 5, 14, 30, tzinfo=UTC), datetime(2026, 12, 5, 15, tzinfo=UTC)),
        (datetime(2026, 12, 5, 23, 45, tzinfo=UTC), datetime(2026, 12, 6, 0, tzinfo=UTC)),
        # A local time is converted to UTC first: 08:40 at UTC-6 is 14:40 UTC.
        (
            datetime(2026, 12, 5, 8, 40, tzinfo=timezone(timedelta(hours=-6))),
            datetime(2026, 12, 5, 15, tzinfo=UTC),
        ),
        # 01:45 CDT just before clocks fall back is 06:45 UTC, so 07:00 UTC is nearest.
        (
            datetime(2027, 11, 7, 1, 45, tzinfo=ZoneInfo("America/Chicago")),
            datetime(2027, 11, 7, 7, tzinfo=UTC),
        ),
    ],
)
def test_nearest_hour(eta: datetime, expected: datetime) -> None:
    assert nearest_hour(eta) == expected


def test_naive_datetimes_are_rejected() -> None:
    with pytest.raises(ValueError):
        nearest_hour(datetime(2026, 12, 5, 14, 0))


def test_snap_to_the_tenth_degree_grid() -> None:
    assert snap(39.7392, -104.9849) == pytest.approx((39.7, -105.0))
    assert snap(41.8756, -87.6244) == pytest.approx((41.9, -87.6))
