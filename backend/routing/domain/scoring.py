"""Turn checkpoints + weather into route-level risk.

- Segment level = the worse of its two endpoints (safety-first).
- A segment touching an unknown checkpoint (no forecast) is Unknown: its miles go to
  ``unknown_miles``, never to a level, and are excluded from the average. Missing data is
  never treated as Low.
- Average risk is distance-weighted over known segments, so short stretches don't count as
  much as long ones.
- A route is blocked if any checkpoint is No Travel, even one bordered only by unknown segments.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from itertools import pairwise

from routing.domain.models import (
    Checkpoint,
    Driver,
    EndSegment,
    RiskLevel,
    RouteRisk,
    ScoredCheckpoint,
    WeatherSample,
)
from routing.domain.risk import assess


def nearest_forecast_hour(eta: datetime) -> datetime:
    """The UTC forecast hour nearest ``eta`` (half past rounds up)."""
    utc = eta.astimezone(UTC)
    floor = utc.replace(minute=0, second=0, microsecond=0)
    return floor + timedelta(hours=1) if utc - floor >= timedelta(minutes=30) else floor


def score_checkpoint(
    checkpoint: Checkpoint, weather: WeatherSample | None, load_lbs: float
) -> ScoredCheckpoint:
    """Classify one checkpoint. ``weather`` is None when the ETA is past the forecast horizon."""
    if weather is None:
        return ScoredCheckpoint(checkpoint, None, None)
    assessment = assess(weather.wind_mph, weather.rain_in_hr, weather.snow_in_hr, load_lbs)
    return ScoredCheckpoint(checkpoint, weather, assessment)


def segment_level(a: ScoredCheckpoint, b: ScoredCheckpoint) -> RiskLevel | None:
    """The stretch between two checkpoints: the worse endpoint, or None if either is unknown."""
    if a.assessment is None or b.assessment is None:
        return None
    return max(a.assessment.level, b.assessment.level)


def score_route(checkpoints: Sequence[ScoredCheckpoint]) -> RouteRisk:
    if len(checkpoints) < 2:
        raise ValueError("a route needs at least 2 checkpoints (origin and destination)")

    miles_per_level = dict.fromkeys(RiskLevel, 0.0)
    driver_miles: dict[RiskLevel, dict[Driver, float]] = {}
    unknown_miles = 0.0
    weighted_sum = 0.0

    ends: list[EndSegment] = []
    last_index = len(checkpoints) - 2
    for index, (a, b) in enumerate(pairwise(checkpoints)):
        miles = b.checkpoint.mile - a.checkpoint.mile
        if miles < 0:
            raise ValueError("checkpoint miles must not decrease along the route")
        level = segment_level(a, b)
        if index == 0:
            ends.append(EndSegment(a, level, miles, index))
        if index == last_index:
            ends.append(EndSegment(b, level, miles, index))
        if level is None:
            unknown_miles += miles
            continue
        miles_per_level[level] += miles
        weighted_sum += level * miles
        drivers = {
            d
            for end in (a.assessment, b.assessment)
            if end is not None and end.level == level
            for d in end.drivers
        }
        per_driver = driver_miles.setdefault(level, {})
        for d in drivers:
            per_driver[d] = per_driver.get(d, 0.0) + miles

    known_miles = sum(miles_per_level.values())
    return RouteRisk(
        total_miles=checkpoints[-1].checkpoint.mile - checkpoints[0].checkpoint.mile,
        miles_per_level=miles_per_level,
        unknown_miles=unknown_miles,
        unknown_checkpoints=sum(1 for c in checkpoints if c.is_unknown),
        avg_risk=weighted_sum / known_miles if known_miles > 0 else None,
        blocked=any(c.level is RiskLevel.NO_TRAVEL for c in checkpoints),
        driver_miles=driver_miles,
        first_segment=ends[0],
        last_segment=ends[-1],
        no_travel_checkpoints=sum(1 for c in checkpoints if c.level is RiskLevel.NO_TRAVEL),
    )
