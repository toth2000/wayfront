from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta

import pytest

from routing.clients.base import LatLon
from routing.clients.weather_api import Series
from routing.domain.models import WeatherSample
from routing.services.geometry import BBox, buffer_bbox
from routing.services.heatmap import HOURS, MAX_POINTS, build_grid, build_heatmap, validate_bbox
from routing.services.trip_planner import CORRIDOR_BUFFER_MILES

START = datetime(2026, 12, 4, 15, 0, tzinfo=UTC)
CORRIDOR = BBox(-105.4847, 38.4861, -87.1345, 42.3804)  # Denver -> Chicago, buffered


def sample(
    hour: datetime, wind: float = 5.0, rain: float = 0.0, snow: float = 0.0
) -> WeatherSample:
    return WeatherSample(hour, wind, None, rain, snow)


class FakeWeather:
    def __init__(self, make: Callable[[LatLon, datetime], WeatherSample | None]) -> None:
        self.make = make
        self.calls: list[tuple[list[LatLon], datetime, datetime]] = []

    def hourly(
        self, points: Sequence[LatLon], start: datetime, end: datetime
    ) -> dict[LatLon, Series]:
        self.calls.append((list(points), start, end))
        hours = [start + timedelta(hours=i) for i in range((end - start) // timedelta(hours=1) + 1)]
        return {p: {h: self.make(p, h) for h in hours} for p in points}


def on_lattice(value: float) -> bool:
    return abs(value * 10 - round(value * 10)) < 1e-9


def test_corridor_grid_is_capped_and_on_the_weather_lattice() -> None:
    grid = build_grid(CORRIDOR)
    assert 150 <= len(grid) <= MAX_POINTS
    assert len(set(grid)) == len(grid)
    assert all(on_lattice(p.lat) and on_lattice(p.lon) for p in grid)
    lats = sorted({p.lat for p in grid})
    lons = sorted({p.lon for p in grid})
    assert lats[0] >= CORRIDOR.south - 0.1 and lats[-1] <= CORRIDOR.north + 0.1
    assert lons[0] >= CORRIDOR.west - 0.1 and lons[-1] <= CORRIDOR.east + 0.1


def test_grid_cells_are_roughly_square_in_miles() -> None:
    grid = build_grid(CORRIDOR)
    lats = sorted({p.lat for p in grid})
    lons = sorted({p.lon for p in grid})
    lat_step = lats[1] - lats[0]
    lon_step_scaled = (lons[1] - lons[0]) * 0.77  # cos(40.4 deg)
    assert lon_step_scaled == pytest.approx(lat_step, rel=0.35)


def test_coast_to_coast_corridor_is_accepted_and_still_capped() -> None:
    # Seattle -> Miami / Boston corners, buffered: wider than any single-region trip.
    box = buffer_bbox(BBox(-122.3, 25.8, -71.1, 47.6), CORRIDOR_BUFFER_MILES)
    validate_bbox(box)
    assert 0 < len(build_grid(box)) <= MAX_POINTS


def test_tiny_bbox_still_has_a_point() -> None:
    grid = build_grid(BBox(-100.02, 40.01, -100.01, 40.02))
    assert grid == [LatLon(40.0, -100.0)]


@pytest.mark.parametrize(
    "box",
    [
        BBox(-100, 41, -99, 40),  # south > north
        BBox(-99, 40, -100, 41),  # west > east
        BBox(-170, 40, -100, 41),  # too wide
        BBox(-100, 86, -99, 87),  # beyond the poles' cut-off
        BBox(-100, 40, float("nan"), 41),
    ],
)
def test_bad_bboxes_are_rejected(box: BBox) -> None:
    with pytest.raises(ValueError):
        validate_bbox(box)


def test_one_call_for_49_hours_from_the_start_hour() -> None:
    weather = FakeWeather(lambda _p, h: sample(h))
    heatmap = build_heatmap(weather, CORRIDOR, START + timedelta(minutes=40), 35_000)
    assert len(weather.calls) == 1
    points, start, end = weather.calls[0]
    assert start == START  # floored to the hour
    assert end == START + timedelta(hours=48)
    assert heatmap.hours[0] == START and len(heatmap.hours) == HOURS
    assert len(heatmap.frames) == HOURS
    assert all(len(frame) == len(points) == len(heatmap.grid) for frame in heatmap.frames)


def test_frames_follow_the_hourly_weather() -> None:
    windy_hour = START + timedelta(hours=5)
    weather = FakeWeather(lambda _p, h: sample(h, wind=50.0 if h == windy_hour else 5.0))
    heatmap = build_heatmap(weather, CORRIDOR, START, 20_000)
    assert set(heatmap.frames[0]) == {0}
    assert set(heatmap.frames[5]) == {3}  # 50 mph is Severe; load under 30,000 lb


@pytest.mark.parametrize(("load", "score"), [(35_000, 2), (40_000, 2), (40_001, 3)])
def test_trip_load_is_applied(load: float, score: int) -> None:
    weather = FakeWeather(lambda _p, h: sample(h, wind=40.0))
    heatmap = build_heatmap(weather, CORRIDOR, START, load)
    assert set(heatmap.frames[0]) == {score}


def test_missing_forecast_is_null_not_low() -> None:
    cutoff = START + timedelta(hours=30)
    weather = FakeWeather(lambda _p, h: sample(h) if h < cutoff else None)
    heatmap = build_heatmap(weather, CORRIDOR, START, 35_000)
    assert set(heatmap.frames[29]) == {0}
    assert set(heatmap.frames[30]) == {None}
