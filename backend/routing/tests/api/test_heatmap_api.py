from typing import Any

from django.test import Client

from routing.services import providers
from routing.services.heatmap import HOURS, MAX_POINTS
from routing.tests.api.conftest import plan_body
from routing.tests.clients.helpers import TRIP


def test_heatmap_for_the_plans_corridor(api: Client) -> None:
    plan = api.post("/api/plan", plan_body(), content_type="application/json").json()
    before = len(providers._fixture_transport().requests)

    response = api.post(
        "/api/heatmap",
        {
            "bbox": plan["corridor_bbox"],
            "start_hour_utc": TRIP["departure_iso"],
            "load_lbs": 35_000,
        },
        content_type="application/json",
    )
    assert response.status_code == 200, response.content
    data: dict[str, Any] = response.json()

    new_hosts = [r.url.host for r in providers._fixture_transport().requests[before:]]
    assert new_hosts == ["api.open-meteo.com"]  # one call for every point and all 49 hours

    assert 0 < len(data["grid"]) <= MAX_POINTS
    assert data["hours"][0] == TRIP["departure_iso"]
    assert len(data["hours"]) == len(data["frames"]) == HOURS
    assert all(len(frame) == len(data["grid"]) for frame in data["frames"])
    scores = {s for frame in data["frames"] for s in frame}
    assert scores <= {0, 1, 2, 3, 4, None}
    timing = response["Server-Timing"]
    assert "total;dur=" in timing
    # One weather call: the plan only cached its own shorter hour window, so every cell misses.
    assert f"weather_cache_misses;desc={len(data['grid'])}" in timing
    assert "calls_open_meteo;desc=1" in timing
