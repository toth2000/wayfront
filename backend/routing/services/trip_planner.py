"""Plan a trip: geocode -> routes -> checkpoints -> weather -> risk -> ranking.

Weather for every checkpoint of every route goes out as one batched lookup (the client dedupes
and snaps to 0.1 degree cells), because routes share road and the free quota likely counts
locations. Each stage is timed; the timings are logged and returned for a Server-Timing header.
"""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Protocol
from zoneinfo import ZoneInfo

from routing.clients.base import LatLon, submit, track_calls
from routing.clients.geocoding_api import Geocoder, GeocodeResult
from routing.clients.routing_api import Route
from routing.domain.checkpoints import (
    DEFAULT_TRUCK_DURATION_FACTOR,
    METERS_PER_MILE,
    build_checkpoints,
)
from routing.domain.local_time import NonexistentLocalTimeError, localize
from routing.domain.models import (
    RiskLevel,
    RouteOption,
    RouteRisk,
    ScoredCheckpoint,
    WeatherSample,
)
from routing.domain.ranking import fastest, recommend
from routing.domain.scoring import score_checkpoint, score_route, segment_level
from routing.services.geometry import (
    CONTINENTAL_US,
    BBox,
    Coord,
    bbox_of,
    buffer_bbox,
    display_line,
    in_bbox,
)
from routing.services.timezones import timezone_at

logger = logging.getLogger(__name__)

ROUTE_IDS = ("A", "B", "C")
CORRIDOR_BUFFER_MILES = 25.0
SAME_PLACE_MILES = 1.0
LEGAL_GROSS_LIMIT_LBS = 80_000
# Synthetic alternatives are optional extras; stop asking for them after this long so the
# whole request stays well inside the 29 s API gateway limit.
ROUTING_BUDGET_S = 12.0
# A departure a few minutes "in the past" is usually clock skew or time spent filling the form.
PAST_GRACE = timedelta(minutes=5)
MAX_AHEAD = timedelta(days=7)


def departure_window_error(
    when: datetime, now: datetime, what: str = "Departure", past_grace: timedelta = PAST_GRACE
) -> str | None:
    """Why ``when`` is outside now - ``past_grace`` .. now + 7 days, or None if it is inside."""
    if when < now - past_grace:
        return f"{what} is in the past."
    if when > now + MAX_AHEAD:
        return f"{what} must be within 7 days from now."
    return None


class RouteSource(Protocol):
    def find_routes(
        self, origin: LatLon, destination: LatLon, *, deadline: float | None = None
    ) -> list[Route]: ...


class WeatherSource(Protocol):
    def samples_at(
        self, queries: Sequence[tuple[float, float, datetime]]
    ) -> list[WeatherSample | None]: ...


class TripInputError(ValueError):
    """The request is well-formed but cannot be planned (e.g. both ends are the same place)."""

    def __init__(self, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.field = field


@dataclass(frozen=True, slots=True)
class PickedPlace:
    """A place chosen from the suggestions: already has coordinates, so it is not geocoded."""

    label: str
    lat: float
    lon: float


@dataclass(frozen=True, slots=True)
class TripRequest:
    """Exactly one of ``departure`` (aware) and ``departure_local`` (naive, at the origin)."""

    origin: str | PickedPlace
    destination: str | PickedPlace
    departure: datetime | None
    load_lbs: float
    interval_miles: int
    departure_local: datetime | None = None

    def __post_init__(self) -> None:
        if (self.departure is None) == (self.departure_local is None):
            raise ValueError("give exactly one of departure and departure_local")
        if self.departure is not None and self.departure.utcoffset() is None:
            raise ValueError("departure must be timezone-aware")
        if self.departure_local is not None and self.departure_local.tzinfo is not None:
            raise ValueError("departure_local must be naive")


@dataclass(frozen=True, slots=True)
class Place:
    query: str
    name: str
    lat: float
    lon: float
    label: str  # "Montauk, NY": how reasons and errors name the place


@dataclass(frozen=True, slots=True)
class RiskSegment:
    """The stretch between two consecutive checkpoints, as a slice of the display line."""

    start_index: int
    end_index: int
    level: RiskLevel | None  # None: no forecast at one end


@dataclass(frozen=True, slots=True)
class PlannedRoute:
    id: str
    name: str
    route: Route
    display_coords: list[Coord]
    risk_segments: list[RiskSegment]
    checkpoints: list[ScoredCheckpoint]
    risk: RouteRisk
    duration_s: float  # truck time: car duration x truck factor
    eta_arrival: datetime


@dataclass(slots=True)
class TripPlan:
    request: TripRequest
    departure: datetime  # in the origin's time zone
    origin_timezone: str
    origin: Place
    destination: Place
    routes: list[PlannedRoute]
    recommended_route_id: str
    fastest_route_id: str
    reasons: list[str]
    warnings: list[str]
    corridor_bbox: BBox
    timings_ms: dict[str, float] = field(default_factory=dict)
    # External requests by service plus weather cache hits/misses (in 0.1 degree cells).
    external_calls: dict[str, int] = field(default_factory=dict)


class _Timer:
    def __init__(self) -> None:
        self.timings_ms: dict[str, float] = {}
        self._start = time.perf_counter()
        self._last = self._start

    def lap(self, stage: str) -> None:
        now = time.perf_counter()
        self.timings_ms[stage] = round((now - self._last) * 1000, 1)
        self._last = now

    def finish(self) -> None:
        self.timings_ms["total"] = round((time.perf_counter() - self._start) * 1000, 1)


def miles_between(a: LatLon, b: LatLon) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a.lat, a.lon, b.lat, b.lon))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * 3958.7613 * math.asin(math.sqrt(h))


class TripPlanner:
    def __init__(
        self,
        geocoder: Geocoder,
        routes: RouteSource,
        weather: WeatherSource,
        *,
        duration_factor: float = DEFAULT_TRUCK_DURATION_FACTOR,
        routing_budget_s: float = ROUTING_BUDGET_S,
        routing_service: str = "osrm",
        monotonic: Callable[[], float] = time.monotonic,
        timezone_of: Callable[[float, float], ZoneInfo | None] = timezone_at,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._geocoder = geocoder
        self._routes = routes
        self._weather = weather
        self._factor = duration_factor
        self._routing_budget_s = routing_budget_s
        self._monotonic = monotonic
        self._timezone_of = timezone_of
        self._now = now
        # Always listed in the call counts, even at zero, so every response has the same keys.
        self._services = ("nominatim", routing_service, "open-meteo")

    def plan(self, req: TripRequest) -> TripPlan:
        with track_calls() as stats:
            plan = self._plan(req)
        plan.external_calls = stats.as_dict(self._services)
        logger.info(
            "plan %s -> %s: %d routes, %d checkpoints; %s; calls %s",
            plan.origin.query,
            plan.destination.query,
            len(plan.routes),
            sum(len(r.checkpoints) for r in plan.routes),
            " ".join(f"{k}={v:.0f}ms" for k, v in plan.timings_ms.items()),
            " ".join(f"{k}={v}" for k, v in plan.external_calls.items()),
        )
        return plan

    def _plan(self, req: TripRequest) -> TripPlan:
        started = self._monotonic()
        timer = _Timer()

        origin, destination = self._geocode(req)
        zone = self._timezone_of(origin.lat, origin.lon)
        departure = _resolve_departure(req, zone or ZoneInfo("UTC"), self._now())
        timer.lap("geocode")

        a, b = LatLon(origin.lat, origin.lon), LatLon(destination.lat, destination.lon)
        if miles_between(a, b) < SAME_PLACE_MILES:
            raise TripInputError(
                f"Origin and destination are the same place ({origin.label}).", "destination"
            )
        found = self._routes.find_routes(a, b, deadline=started + self._routing_budget_s)
        routes = found[: len(ROUTE_IDS)]
        timer.lap("routes")

        per_route = [
            build_checkpoints(r.geometry, req.interval_miles, departure, self._factor)
            for r in routes
        ]
        timer.lap("checkpoints")

        queries = [(cp.lat, cp.lon, cp.eta) for cps in per_route for cp in cps]
        samples = self._weather.samples_at(queries)
        timer.lap("weather")

        planned: list[PlannedRoute] = []
        options: list[RouteOption] = []
        offset = 0
        for route_id, route, cps in zip(ROUTE_IDS, routes, per_route, strict=False):
            scored = [
                score_checkpoint(cp, sample, req.load_lbs)
                for cp, sample in zip(cps, samples[offset : offset + len(cps)], strict=True)
            ]
            offset += len(cps)
            risk = score_route(scored)
            name = f"Route {route_id}"
            duration_s = route.duration_s * self._factor
            options.append(RouteOption(route_id, name, duration_s, risk))
            coords, segments = _display(route, scored)
            planned.append(
                PlannedRoute(
                    id=route_id,
                    name=name,
                    route=route,
                    display_coords=coords,
                    risk_segments=segments,
                    checkpoints=scored,
                    risk=risk,
                    duration_s=duration_s,
                    eta_arrival=cps[-1].eta,
                )
            )
        recommendation = recommend(options, origin=origin.label, destination=destination.label)
        corridor = buffer_bbox(
            bbox_of(r.route.geometry.coordinates for r in planned), CORRIDOR_BUFFER_MILES
        )
        timer.lap("score")
        timer.finish()

        warnings = _warnings(req, planned)
        if zone is None:
            warnings.insert(0, "The origin's time zone is unknown; times are in UTC.")
        return TripPlan(
            request=req,
            departure=departure,
            origin_timezone=(zone or ZoneInfo("UTC")).key,
            origin=origin,
            destination=destination,
            routes=planned,
            recommended_route_id=recommendation.winner.route_id,
            fastest_route_id=fastest(options).route_id,
            reasons=recommendation.reasons,
            warnings=warnings,
            corridor_bbox=corridor,
            timings_ms=timer.timings_ms,
        )

    def _geocode(self, req: TripRequest) -> tuple[Place, Place]:
        ends = (req.origin, req.destination)
        texts = [q for q in ends if isinstance(q, str)]
        # The geocoder's rate limiter still spaces two requests 1 s apart; running them in
        # parallel only overlaps their network latency.
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [submit(pool, self._geocoder.geocode, q) for q in texts]
            found: dict[str, GeocodeResult] = {
                q: f.result() for q, f in zip(texts, futures, strict=True)
            }

        def place(end: str | PickedPlace, field: str) -> Place:
            if isinstance(end, PickedPlace):
                return Place(end.label, end.label, end.lat, end.lon, end.label)
            hit = found[end]
            label = hit.label or hit.display_name
            # The geocoder's US filter includes Alaska and Hawaii; picked places are held to
            # the contiguous states, so typed text is too (Alaska routes through Canada).
            if not in_bbox(hit.lat, hit.lon, CONTINENTAL_US):
                raise TripInputError(f"{label} is outside the contiguous United States.", field)
            return Place(end, hit.display_name, hit.lat, hit.lon, label)

        return place(req.origin, "origin"), place(req.destination, "destination")


def _resolve_departure(req: TripRequest, zone: ZoneInfo, now: datetime) -> datetime:
    """The departure as an aware time in the origin's zone, inside the allowed window."""
    if req.departure is not None:
        return req.departure.astimezone(zone)
    assert req.departure_local is not None
    try:
        departure = localize(req.departure_local, zone)
    except NonexistentLocalTimeError as exc:
        raise TripInputError(str(exc), "departure_local") from exc
    # Checked here, not in the serializer: the wall time means nothing until the origin's
    # zone is known.
    error = departure_window_error(departure, now)
    if error:
        stamp = f"{departure:%Y-%m-%d %H:%M} {departure.tzname()}"
        raise TripInputError(f"{error} Read as {stamp} at the origin.", "departure_local")
    return departure


def _display(route: Route, scored: list[ScoredCheckpoint]) -> tuple[list[Coord], list[RiskSegment]]:
    geometry = route.geometry
    coords, at = display_line(
        geometry.coordinates,
        geometry.distances_m,
        [c.checkpoint.mile * METERS_PER_MILE for c in scored],
        [(c.checkpoint.lon, c.checkpoint.lat) for c in scored],
    )
    segments = [
        RiskSegment(at[i], at[i + 1], segment_level(scored[i], scored[i + 1]))
        for i in range(len(scored) - 1)
    ]
    return coords, segments


def _warnings(req: TripRequest, routes: list[PlannedRoute]) -> list[str]:
    warnings: list[str] = []
    if len(routes) < len(ROUTE_IDS):
        n = len(routes)
        found = "1 distinct route was" if n == 1 else f"{n} distinct routes were"
        warnings.append(f"Only {found} found between these places.")
    synthetic = [r.name for r in routes if r.route.synthetic]
    if synthetic:
        warnings.append(
            f"{_join(synthetic)} {'was' if len(synthetic) == 1 else 'were'} found by routing "
            "through a detour waypoint, because the routing service returned fewer than "
            f"{len(ROUTE_IDS)} alternatives."
        )
    if req.load_lbs > LEGAL_GROSS_LIMIT_LBS:
        warnings.append(
            f"A load of {req.load_lbs:,.0f} lb is over the {LEGAL_GROSS_LIMIT_LBS:,} lb US "
            "federal gross weight limit; routes are scored as entered."
        )
    for r in routes:
        if r.risk.unknown_checkpoints:
            n = r.risk.unknown_checkpoints
            warnings.append(
                f"{r.name}: {n} checkpoint{'s' if n != 1 else ''} beyond the forecast horizon "
                "have no forecast; those miles count as unknown, never as Low."
            )
    return warnings


def _join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
