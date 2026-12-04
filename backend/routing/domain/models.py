"""Domain value objects. Pure Python: no Django, no HTTP."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import IntEnum, StrEnum


class RiskLevel(IntEnum):
    """Risk levels; the integer value is the score used for averages."""

    LOW = 0
    MODERATE = 1
    HIGH = 2
    SEVERE = 3
    NO_TRAVEL = 4

    @property
    def label(self) -> str:
        return _LABELS[self]


_LABELS = {
    RiskLevel.LOW: "Low",
    RiskLevel.MODERATE: "Moderate",
    RiskLevel.HIGH: "High",
    RiskLevel.SEVERE: "Severe",
    RiskLevel.NO_TRAVEL: "No Travel",
}


class Driver(StrEnum):
    """Which factor set a checkpoint's level."""

    WIND = "wind"
    RAIN = "rain"
    SNOW = "snow"
    LOAD = "load"


@dataclass(frozen=True, slots=True)
class RouteGeometry:
    """A route polyline with per-segment distance and duration, as the routing API returns it.

    ``coordinates`` are (lon, lat) pairs (GeoJSON order). ``distances_m[i]`` and
    ``durations_s[i]`` describe the stretch from vertex ``i`` to vertex ``i + 1``.
    """

    coordinates: tuple[tuple[float, float], ...]
    distances_m: tuple[float, ...]
    durations_s: tuple[float, ...]

    def __post_init__(self) -> None:
        n = len(self.coordinates)
        if n < 2:
            raise ValueError("a route needs at least 2 coordinates")
        if len(self.distances_m) != n - 1 or len(self.durations_s) != n - 1:
            raise ValueError("distances_m and durations_s must have len(coordinates) - 1 entries")
        if any(d < 0 for d in self.distances_m) or any(d < 0 for d in self.durations_s):
            raise ValueError("segment distances and durations must be non-negative")


@dataclass(frozen=True, slots=True)
class Checkpoint:
    """A point on a route where weather is sampled."""

    lat: float
    lon: float
    mile: float  # miles from the origin along the route
    eta: datetime  # timezone-aware, already scaled by the truck duration factor


@dataclass(frozen=True, slots=True)
class WeatherSample:
    """Forecast values for one location at one forecast hour (UTC)."""

    forecast_hour: datetime
    wind_mph: float
    gust_mph: float | None
    rain_in_hr: float  # rain + showers
    snow_in_hr: float


@dataclass(frozen=True, slots=True)
class Assessment:
    """The risk level at a checkpoint and the factors that drove it."""

    level: RiskLevel
    drivers: tuple[Driver, ...]


@dataclass(frozen=True, slots=True)
class ScoredCheckpoint:
    """A checkpoint with its weather and risk. ``weather``/``assessment`` are None when the
    forecast is unavailable (ETA beyond the horizon); such checkpoints are *unknown*."""

    checkpoint: Checkpoint
    weather: WeatherSample | None
    assessment: Assessment | None

    def __post_init__(self) -> None:
        if (self.weather is None) != (self.assessment is None):
            raise ValueError("weather and assessment must both be set or both be None")

    @property
    def level(self) -> RiskLevel | None:
        return self.assessment.level if self.assessment else None

    @property
    def is_unknown(self) -> bool:
        return self.assessment is None


@dataclass(frozen=True, slots=True)
class EndSegment:
    """The stretch between a route's origin (or destination) and the nearest checkpoint."""

    endpoint: ScoredCheckpoint  # the origin or destination itself
    level: RiskLevel | None  # the stretch's level; None if unknown
    miles: float
    index: int  # position among the route's segments; one segment is both ends on a short route


@dataclass(frozen=True, slots=True)
class RouteRisk:
    """Aggregated risk for a whole route."""

    total_miles: float
    miles_per_level: dict[RiskLevel, float] = field(hash=False)
    unknown_miles: float
    unknown_checkpoints: int
    avg_risk: float | None  # distance-weighted over known segments; None if nothing is known
    blocked: bool  # any No Travel checkpoint
    # Miles at each level attributed to each factor that set it. A segment counts for every
    # driver of the endpoint(s) that gave it its level, so drivers can overlap.
    driver_miles: dict[RiskLevel, dict[Driver, float]] = field(default_factory=dict, hash=False)
    first_segment: EndSegment | None = None
    last_segment: EndSegment | None = None
    no_travel_checkpoints: int = 0

    def miles(self, level: RiskLevel) -> float:
        return self.miles_per_level.get(level, 0.0)

    def dominant_drivers(self, level: RiskLevel) -> tuple[Driver, ...]:
        """The factor(s) behind the most miles at ``level`` (ties kept), in Driver order."""
        by_driver = self.driver_miles.get(level, {})
        if not by_driver:
            return ()
        top = max(by_driver.values())
        return tuple(d for d in Driver if by_driver.get(d, -1.0) >= top - 0.05)


@dataclass(frozen=True, slots=True)
class RouteOption:
    """What ranking needs to know about one route."""

    route_id: str
    name: str  # display name, e.g. "Route A"
    duration_s: float  # truck travel time (factor already applied)
    risk: RouteRisk
