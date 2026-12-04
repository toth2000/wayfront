"""The whole plan pipeline on recorded responses: geocode, routes, weather, risk, ranking."""

from datetime import datetime
from typing import Any

import pytest
from django.test import Client

from routing.domain.models import RiskLevel, RouteOption, RouteRisk
from routing.domain.ranking import recommend
from routing.domain.risk import assess
from routing.services import providers
from routing.tests.api.conftest import plan_body
from routing.tests.clients.helpers import TRIP

LEVELS = ["low", "moderate", "high", "severe", "no_travel"]


@pytest.fixture
def plan(api: Client) -> dict[str, Any]:
    response = api.post("/api/plan", plan_body(), content_type="application/json")
    assert response.status_code == 200, response.content
    data: dict[str, Any] = response.json()
    return data


def test_response_shape(plan: dict[str, Any]) -> None:
    assert set(plan) >= {
        "routes",
        "recommended_route_id",
        "fastest_route_id",
        "reasons",
        "warnings",
        "corridor_bbox",
        "origin",
        "destination",
    }
    assert [r["id"] for r in plan["routes"]] == ["A", "B", "C"]
    assert [r["synthetic"] for r in plan["routes"]] == [False, False, True]
    assert plan["reasons"] and all(isinstance(r, str) for r in plan["reasons"])
    assert len(plan["corridor_bbox"]) == 4

    for route, recorded in zip(plan["routes"], TRIP["routes"], strict=True):
        assert route["distance_mi"] == recorded["distance_mi"]
        assert route["duration_s"] == pytest.approx(
            recorded["car_duration_h"] * 3600 * 1.10, rel=1e-3
        )
        assert route["geometry"]["type"] == "LineString"
        assert 2 <= len(route["geometry"]["coordinates"]) < 2000
        assert set(route["miles_per_level"]) == set(LEVELS)
        assert sum(route["miles_per_level"].values()) + route["unknown_miles"] == pytest.approx(
            route["distance_mi"], abs=0.1
        )
        cps = route["checkpoints"]
        assert cps[0]["mile"] == 0
        assert cps[-1]["mile"] == pytest.approx(route["distance_mi"], abs=0.1)
        assert cps[-1]["eta"] == route["eta_arrival"]
        # 50 mi spacing: every interior checkpoint sits on a multiple of 50.
        assert all(c["mile"] == pytest.approx(50 * i, abs=0.1) for i, c in enumerate(cps[:-1]))
        for c in cps:
            assert set(c) == {
                "lat",
                "lon",
                "mile",
                "eta",
                "forecast_hour",
                "wind_mph",
                "gust_mph",
                "rain_in_hr",
                "snow_in_hr",
                "level",
                "score",
                "drivers",
            }


def test_checkpoint_levels_match_the_raw_weather(plan: dict[str, Any]) -> None:
    for route in plan["routes"]:
        for c in route["checkpoints"]:
            expected = assess(c["wind_mph"], c["rain_in_hr"], c["snow_in_hr"], 35_000)
            assert c["score"] == int(expected.level)
            assert c["level"] == LEVELS[c["score"]]
            assert c["drivers"] == [str(d) for d in expected.drivers]


def test_forecast_hour_is_the_hour_nearest_the_eta(plan: dict[str, Any]) -> None:
    for c in plan["routes"][0]["checkpoints"]:
        eta = datetime.fromisoformat(c["eta"])
        hour = datetime.fromisoformat(c["forecast_hour"])
        assert abs((eta - hour).total_seconds()) <= 30 * 60 + 1


def test_recommendation_agrees_with_the_ranking_of_the_returned_numbers(
    plan: dict[str, Any],
) -> None:
    options = [
        RouteOption(
            r["id"],
            r["name"],
            r["duration_s"],
            RouteRisk(
                total_miles=r["distance_mi"],
                miles_per_level={
                    RiskLevel(i): r["miles_per_level"][k] for i, k in enumerate(LEVELS)
                },
                unknown_miles=r["unknown_miles"],
                unknown_checkpoints=r["unknown_checkpoints"],
                avg_risk=r["avg_risk"],
                blocked=r["blocked"],
            ),
        )
        for r in plan["routes"]
    ]
    assert recommend(options).winner.route_id == plan["recommended_route_id"]


def test_one_batched_weather_call_for_all_routes(api: Client) -> None:
    api.post("/api/plan", plan_body(), content_type="application/json")
    transport = providers._fixture_transport()
    hosts = [r.url.host for r in transport.requests]
    assert hosts.count("api.open-meteo.com") == 1
    assert hosts.count("nominatim.openstreetmap.org") == 2
    assert hosts.count("router.project-osrm.org") == 2


def test_repeat_plan_is_served_from_the_caches(api: Client) -> None:
    api.post("/api/plan", plan_body(), content_type="application/json")
    before = len(providers._fixture_transport().requests)
    api.post("/api/plan", plan_body(), content_type="application/json")
    hosts = [r.url.host for r in providers._fixture_transport().requests[before:]]
    assert "api.open-meteo.com" not in hosts
    assert "nominatim.openstreetmap.org" not in hosts


def server_timing(header: str) -> dict[str, str]:
    """{"geocode": "dur=12.3", "calls_osrm": "desc=2", ...}"""
    entries = [part.strip().split(";", 1) for part in header.split(",")]
    return {name: rest for name, rest in entries}


def test_server_timing_lists_every_stage_then_the_call_counts(api: Client) -> None:
    response = api.post("/api/plan", plan_body(), content_type="application/json")
    names = list(server_timing(response["Server-Timing"]))
    assert names == [
        "geocode",
        "routes",
        "checkpoints",
        "weather",
        "score",
        "total",
        "calls_nominatim",
        "calls_osrm",
        "calls_open_meteo",
        "weather_cache_hits",
        "weather_cache_misses",
    ]


def test_plan_reports_exact_external_call_counts(api: Client) -> None:
    first = server_timing(
        api.post("/api/plan", plan_body(), content_type="application/json")["Server-Timing"]
    )
    # 2 geocodes; OSRM gave 2 routes, plus 1 via-waypoint call; 1 batched weather call for the
    # trip's 57 unique 0.1 degree cells, none cached yet.
    assert first["calls_nominatim"] == "desc=2"
    assert first["calls_osrm"] == "desc=2"
    assert first["calls_open_meteo"] == "desc=1"
    assert first["weather_cache_hits"] == "desc=0"
    assert first["weather_cache_misses"] == f"desc={TRIP['weather_locations']}"

    again = server_timing(
        api.post("/api/plan", plan_body(), content_type="application/json")["Server-Timing"]
    )
    # Geocodes and weather come from the caches; routes are not cached.
    assert again["calls_nominatim"] == "desc=0"
    assert again["calls_osrm"] == "desc=2"
    assert again["calls_open_meteo"] == "desc=0"
    assert again["weather_cache_hits"] == f"desc={TRIP['weather_locations']}"
    assert again["weather_cache_misses"] == "desc=0"


def test_fastest_route_is_reported(plan: dict[str, Any]) -> None:
    by_time = min(plan["routes"], key=lambda r: (r["duration_s"], r["id"]))
    assert plan["fastest_route_id"] == by_time["id"] == "A"
