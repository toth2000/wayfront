"""Per-checkpoint risk classification: weather thresholds, then load rules.

Boundaries are half-open ``[lower, upper)``, so a value on a shared boundary takes the more
dangerous level (safety-first). The threshold table's own wording overrides that at the top:
No Travel is ``>= 55`` mph wind, ``> 1.00`` in/hr rain and ``> 3.0`` in/hr snow.
"""

from __future__ import annotations

import math

from routing.domain.models import Assessment, Driver, RiskLevel

# Lower bounds (inclusive) of Moderate, High and Severe.
_WIND_BOUNDS = (25.0, 35.0, 45.0)
_RAIN_BOUNDS = (0.10, 0.25, 0.50)
_SNOW_BOUNDS = (0.5, 1.0, 2.0)

WIND_NO_TRAVEL_MPH = 55.0  # >= is No Travel
RAIN_NO_TRAVEL_IN_HR = 1.00  # > is No Travel
SNOW_NO_TRAVEL_IN_HR = 3.0  # > is No Travel

LOAD_NO_TRAVEL_LBS = 30_000  # wind 45-54 and load > this: No Travel
LOAD_SEVERE_LBS = 40_000  # wind 35-44 and load > this: Severe


def _check(value: float, name: str) -> None:
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be a finite non-negative number, got {value!r}")


def _below_no_travel(value: float, bounds: tuple[float, float, float]) -> RiskLevel:
    moderate, high, severe = bounds
    if value < moderate:
        return RiskLevel.LOW
    if value < high:
        return RiskLevel.MODERATE
    if value < severe:
        return RiskLevel.HIGH
    return RiskLevel.SEVERE


def classify_wind(mph: float) -> RiskLevel:
    _check(mph, "wind_mph")
    if mph >= WIND_NO_TRAVEL_MPH:
        return RiskLevel.NO_TRAVEL
    return _below_no_travel(mph, _WIND_BOUNDS)


def classify_rain(in_hr: float) -> RiskLevel:
    _check(in_hr, "rain_in_hr")
    if in_hr > RAIN_NO_TRAVEL_IN_HR:
        return RiskLevel.NO_TRAVEL
    return _below_no_travel(in_hr, _RAIN_BOUNDS)


def classify_snow(in_hr: float) -> RiskLevel:
    _check(in_hr, "snow_in_hr")
    if in_hr > SNOW_NO_TRAVEL_IN_HR:
        return RiskLevel.NO_TRAVEL
    return _below_no_travel(in_hr, _SNOW_BOUNDS)


def _load_rule_level(wind_mph: float, load_lbs: float) -> RiskLevel | None:
    """The level a load rule demands, or None if no load rule applies.

    Wind >= 55 is already No Travel from the wind table for any load, so it needs no rule here.
    """
    wind_level = classify_wind(wind_mph)
    if wind_level is RiskLevel.SEVERE and load_lbs > LOAD_NO_TRAVEL_LBS:
        return RiskLevel.NO_TRAVEL
    if wind_level is RiskLevel.HIGH and load_lbs > LOAD_SEVERE_LBS:
        return RiskLevel.SEVERE
    return None


def _check_load(load_lbs: float) -> None:
    if not math.isfinite(load_lbs) or load_lbs <= 0:
        raise ValueError(f"load_lbs must be a positive number, got {load_lbs!r}")


def apply_load_rules(level: RiskLevel, wind_mph: float, load_lbs: float) -> RiskLevel:
    """Raise ``level`` if a load rule demands it. Never lowers it."""
    _check_load(load_lbs)
    rule = _load_rule_level(wind_mph, load_lbs)
    return level if rule is None else max(level, rule)


def assess(wind_mph: float, rain_in_hr: float, snow_in_hr: float, load_lbs: float) -> Assessment:
    """Checkpoint level = worst of wind/rain/snow, then load rules (raise-only).

    Drivers are the factors at the final level, in the order wind, rain, snow. ``load`` is
    added (with ``wind``) when a load rule lifted wind to the final level. A Low checkpoint has
    no drivers.
    """
    _check_load(load_lbs)
    wind = classify_wind(wind_mph)
    rain = classify_rain(rain_in_hr)
    snow = classify_snow(snow_in_hr)

    rule = _load_rule_level(wind_mph, load_lbs)
    wind_effective = wind if rule is None else max(wind, rule)
    level = max(wind_effective, rain, snow)

    if level is RiskLevel.LOW:
        return Assessment(level, ())

    drivers: list[Driver] = []
    if wind_effective == level:
        drivers.append(Driver.WIND)
    if rain == level:
        drivers.append(Driver.RAIN)
    if snow == level:
        drivers.append(Driver.SNOW)
    if wind_effective == level and wind_effective > wind:
        drivers.append(Driver.LOAD)
    return Assessment(level, tuple(drivers))
