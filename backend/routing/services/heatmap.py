"""Corridor heatmap: a coarse grid over the trip's bounding box, scored for 49 hourly frames.

Every grid point sits on the weather client's 0.1 degree cells, so each point is exactly one
cached location and nothing is fetched twice. All 49 hours come from one ``hourly`` call;
points are capped at ``MAX_POINTS`` because the free weather quota likely counts locations.
Scores use the same risk rules and load as the route checkpoints.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from routing.clients.base import LatLon
from routing.clients.weather_api import GRID_DEG, Series, cell_of, floor_hour
from routing.domain.risk import assess
from routing.services.geometry import MAX_LAT, BBox

HOURS = 49  # the slider covers 0..48 h after the departure hour
MAX_POINTS = 250
# The contiguous US is ~58 degrees wide, so a coast-to-coast corridor plus its buffer must fit.
# The point cap, not the span, bounds the quota; this only refuses boxes no trip could need.
MAX_SPAN_DEG = 65.0


class HourlyWeather(Protocol):
    def hourly(
        self, points: Sequence[LatLon], start: datetime, end: datetime
    ) -> dict[LatLon, Series]: ...


@dataclass(frozen=True, slots=True)
class Heatmap:
    grid: list[LatLon]
    hours: list[datetime]
    frames: list[list[int | None]]  # frames[h][i]: risk score at grid[i], None = no forecast


def validate_bbox(box: BBox) -> None:
    if not all(math.isfinite(v) for v in box):
        raise ValueError("bbox values must be finite numbers")
    if not (-MAX_LAT <= box.south < box.north <= MAX_LAT):
        raise ValueError(f"bbox needs -{MAX_LAT:g} <= south < north <= {MAX_LAT:g}")
    if not (-180.0 <= box.west < box.east <= 180.0):
        raise ValueError("bbox needs -180 <= west < east <= 180")
    if box.north - box.south > MAX_SPAN_DEG or box.east - box.west > MAX_SPAN_DEG:
        raise ValueError(f"bbox may span at most {MAX_SPAN_DEG:g} degrees each way")


def _axis(low: float, high: float, step: float) -> list[float]:
    """Points ``step`` apart, centred on [low, high], on the 0.1 degree lattice."""
    count = math.floor((high - low) / step + 1e-9) + 1
    start = (low + high) / 2 - (count - 1) * step / 2
    start = round(start / GRID_DEG) * GRID_DEG
    return [round(start + i * step, 1) for i in range(count)]


def build_grid(box: BBox, max_points: int = MAX_POINTS) -> list[LatLon]:
    """The densest grid of roughly square cells (in miles) with at most ``max_points``."""
    validate_bbox(box)
    cos_lat = max(math.cos(math.radians((box.south + box.north) / 2)), 0.05)
    k = 1
    while True:
        lat_step = k * GRID_DEG
        # Longitude degrees shrink with latitude: widen the step so cells stay square.
        lon_step = max(1, round(k / cos_lat)) * GRID_DEG
        lats = _axis(box.south, box.north, lat_step)
        lons = _axis(box.west, box.east, lon_step)
        if len(lats) * len(lons) <= max_points:
            break
        k += 1
    points = (cell_of(lat, lon) for lat in lats for lon in lons)
    return list(dict.fromkeys(points))


def build_heatmap(weather: HourlyWeather, box: BBox, start: datetime, load_lbs: float) -> Heatmap:
    grid = build_grid(box)
    start_h = floor_hour(start)
    hours = [start_h + timedelta(hours=h) for h in range(HOURS)]
    series = weather.hourly(grid, hours[0], hours[-1])

    frames: list[list[int | None]] = []
    for hour in hours:
        frame: list[int | None] = []
        for point in grid:
            sample = series[point].get(hour)
            if sample is None:
                frame.append(None)
            else:
                level = assess(sample.wind_mph, sample.rain_in_hr, sample.snow_in_hr, load_lbs)
                frame.append(int(level.level))
        frames.append(frame)
    return Heatmap(grid=grid, hours=hours, frames=frames)
