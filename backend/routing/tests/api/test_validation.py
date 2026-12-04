from datetime import datetime, timedelta
from typing import Any

import pytest
from django.test import Client

from routing.api.serializers import HeatmapRequestSerializer
from routing.clients.base import (
    InvalidResponseError,
    RateLimitedError,
    UpstreamError,
    UpstreamTimeoutError,
    WeatherServiceBusyError,
)
from routing.services import providers
from routing.tests.api.conftest import plan_body
from routing.tests.clients.helpers import RECORDED_AT, TRIP


def post(api: Client, path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    response = api.post(path, body, content_type="application/json")
    return response.status_code, response.json()


def iso(delta: timedelta) -> str:
    return (RECORDED_AT + delta).isoformat()


@pytest.mark.parametrize(
    ("overrides", "field", "text"),
    [
        ({"departure_iso": iso(timedelta(hours=-1))}, "departure_iso", "in the past"),
        ({"departure_iso": iso(timedelta(days=7, minutes=1))}, "departure_iso", "within 7 days"),
        ({"departure_iso": "2026-12-04T10:00:00"}, "departure_iso", "UTC offset"),
        ({"departure_iso": "tomorrow"}, "departure_iso", "ISO 8601"),
        ({"interval_miles": 30}, "interval_miles", "10, 25 or 50"),
        ({"load_lbs": 0}, "load_lbs", "positive"),
        ({"load_lbs": -5}, "load_lbs", "positive"),
        ({"load_lbs": "NaN"}, "load_lbs", "number"),
        ({"origin": "   "}, "origin", ""),
        ({"destination": " denver,   CO "}, "destination", "different from the origin"),
    ],
)
def test_bad_plan_input_is_a_400_with_details(
    api: Client, overrides: dict[str, Any], field: str, text: str
) -> None:
    status, body = post(api, "/api/plan", plan_body(**overrides))
    assert status == 400
    assert text in body["error"]
    assert field in body["details"]


def test_missing_fields_are_listed(api: Client) -> None:
    status, body = post(api, "/api/plan", {})
    assert status == 400
    assert set(body["details"]) == {"origin", "destination", "load_lbs", "interval_miles"}


@pytest.mark.parametrize(
    "departure",
    [
        {},
        {"departure_iso": TRIP["departure_iso"], "departure_local": "2026-12-03T14:00"},
    ],
)
def test_exactly_one_departure_field_is_required(api: Client, departure: dict[str, str]) -> None:
    body = plan_body(**departure)
    if "departure_iso" not in departure:
        del body["departure_iso"]
    status, data = post(api, "/api/plan", body)
    assert status == 400
    assert "departure_local" in data["details"]


@pytest.mark.parametrize(
    ("value", "text"),
    [("2026-12-03T14:00-07:00", "without a UTC offset"), ("2pm tomorrow", "local date-time")],
)
def test_bad_local_departure_is_a_400(api: Client, value: str, text: str) -> None:
    body = plan_body(departure_local=value)
    del body["departure_iso"]
    status, data = post(api, "/api/plan", body)
    assert status == 400
    assert text in data["error"]
    assert "departure_local" in data["details"]


def test_a_few_minutes_late_is_tolerated_as_clock_skew(api: Client) -> None:
    # Validation passes; the (unrecorded) trip then fails offline, which is a 503, not a 400.
    status, _ = post(api, "/api/plan", plan_body(departure_iso=iso(timedelta(minutes=-4))))
    assert status != 400


def test_unknown_address(api: Client) -> None:
    status, body = post(api, "/api/plan", plan_body(destination=TRIP["not_found_query"]))
    assert status == 400
    assert TRIP["not_found_query"] in body["error"]


def test_heavy_load_warns_but_plans(api: Client) -> None:
    status, body = post(api, "/api/plan", plan_body(load_lbs=85_000))
    assert status == 200
    assert any("80,000 lb" in w for w in body["warnings"])


class _Failing:
    def __init__(self, error: Exception) -> None:
        self.error = error

    def samples_at(self, _queries: object) -> list[None]:
        raise self.error


@pytest.mark.parametrize(
    ("error", "status", "text"),
    [
        (WeatherServiceBusyError(), 503, "Weather service busy, try again shortly."),
        (RateLimitedError("open-meteo", "429"), 503, "busy"),
        (UpstreamTimeoutError("open-meteo", "timed out"), 504, "did not answer in time"),
        (UpstreamError("open-meteo", "HTTP 502"), 502, "not working"),
        (InvalidResponseError("open-meteo", "bad units"), 502, "not working"),
    ],
)
def test_weather_failures_map_to_clear_statuses(
    api: Client, monkeypatch: pytest.MonkeyPatch, error: Exception, status: int, text: str
) -> None:
    with monkeypatch.context() as patch:
        patch.setattr(providers, "weather", lambda: _Failing(error))
        code, body = post(api, "/api/plan", plan_body())
    assert code == status
    assert text in body["error"]
    assert set(body) == {"error"}  # never a partial plan


def test_unrecorded_trip_offline_explains_itself(api: Client) -> None:
    status, body = post(api, "/api/plan", plan_body(origin="Omaha, NE"))
    assert status == 503
    assert "WAYFRONT_LIVE_APIS=1" in body["error"]


def test_malformed_json_is_a_400(api: Client) -> None:
    response = api.post("/api/plan", "{not json", content_type="application/json")
    assert response.status_code == 400
    assert "error" in response.json()


def test_get_is_not_allowed(api: Client) -> None:
    response = api.get("/api/plan")
    assert response.status_code == 405
    assert "error" in response.json()


# --- Heatmap input ------------------------------------------------------------------------


def heatmap_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "bbox": [-105.5, 38.5, -87.1, 42.4],
        "start_hour_utc": TRIP["departure_iso"],
        "load_lbs": 35_000,
    }
    body.update(overrides)
    return body


@pytest.mark.parametrize(
    ("overrides", "field"),
    [
        ({"bbox": [-100, 41, -99, 40]}, "bbox"),
        ({"bbox": [-170, 40, -100, 41]}, "bbox"),
        ({"bbox": [-100, 40, -99]}, "bbox"),
        ({"start_hour_utc": iso(timedelta(days=-1))}, "start_hour_utc"),
        ({"start_hour_utc": iso(timedelta(hours=-4))}, "start_hour_utc"),
        ({"start_hour_utc": iso(timedelta(days=8))}, "start_hour_utc"),
        ({"start_hour_utc": datetime(2026, 12, 4, 10).isoformat()}, "start_hour_utc"),
        ({"load_lbs": 0}, "load_lbs"),
    ],
)
def test_bad_heatmap_input_is_a_400(api: Client, overrides: dict[str, Any], field: str) -> None:
    status, body = post(api, "/api/heatmap", heatmap_body(**overrides))
    assert status == 400
    assert field in body["details"]


def test_heatmap_start_hours_ago_is_accepted_for_a_retry() -> None:
    # A "depart now" plan whose heatmap is retried later still has a start in the past.
    data = heatmap_body(start_hour_utc=iso(timedelta(hours=-2)))
    serializer = HeatmapRequestSerializer(data=data, context={"now": RECORDED_AT})
    assert serializer.is_valid(), serializer.errors


@pytest.mark.parametrize(
    ("place", "text"),
    [
        ({"label": "Anchorage, AK", "lat": 61.22, "lon": -149.9}, "outside the contiguous"),
        ({"label": "Null Island", "lat": 0, "lon": 0}, "outside the contiguous"),
        ({"label": "Denver, CO", "lat": "NaN", "lon": -104.98}, "outside the contiguous"),
        ({"label": "Denver, CO", "lat": 39.7}, "numeric lat and lon"),
        ({"label": "Denver, CO", "lat": "north", "lon": -104.98}, "numeric lat and lon"),
        ({"label": "", "lat": 39.7, "lon": -104.98}, "blank"),
        (["Denver, CO"], "place name"),
        (42, "place name"),
    ],
)
def test_bad_picked_place_is_a_400(api: Client, place: object, text: str) -> None:
    status, body = post(api, "/api/plan", plan_body(origin=place))
    assert status == 400
    assert text in body["error"]
    assert "origin" in body["details"]


def test_same_picked_and_typed_place_is_a_400(api: Client) -> None:
    denver = {"label": "Denver, CO", "lat": 39.74, "lon": -104.98}
    status, body = post(api, "/api/plan", plan_body(origin=denver, destination="denver, co"))
    assert status == 400
    assert "different from the origin" in body["error"]
