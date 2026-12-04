"""Driving routes from OSRM (default) or Mapbox, plus synthetic alternatives when needed.

OSRM's ``alternatives=3`` is a request, not a promise (Denver -> Chicago returns 2), and a
request with a via-waypoint returns a single route. So when fewer than 3 distinct routes come
back, :class:`RouteFinder` routes again through a waypoint pushed perpendicular to the main
route at its midpoint (both sides, two offsets), and drops any route that overlaps an accepted
one by more than 90%. Routes made this way are marked ``synthetic``.

Both providers return car routes; truck restrictions are not modeled.
"""

from __future__ import annotations

import bisect
import logging
import math
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, replace
from typing import Protocol

import httpx

from routing.clients.base import (
    DEFAULT_BACKOFF_S,
    DEFAULT_RETRIES,
    DEFAULT_USER_AGENT,
    InvalidResponseError,
    LatLon,
    NoRouteError,
    NotFoundError,
    RateLimitedError,
    RateLimiter,
    UpstreamError,
    json_body,
    send_with_retries,
)
from routing.domain.models import RouteGeometry

logger = logging.getLogger(__name__)

OSRM_URL = "https://router.project-osrm.org"
MAPBOX_URL = "https://api.mapbox.com"

# Shared by every OSRM client in the process: the demo server allows about 1 request/second.
# Per-process only: each warm Lambda container has its own 1 req/s budget (see RateLimiter).
OSRM_LIMITER = RateLimiter(1.0)

ROUTE_COUNT = 3
OFFSET_FRACTIONS = (0.08, 0.15)  # waypoint offset as a share of the main route's length
OVERLAP_THRESHOLD = 0.90

_EARTH_RADIUS_M = 6_371_008.8
_NO_ROUTE_CODES = frozenset({"NoRoute", "NoSegment"})


@dataclass(frozen=True, slots=True)
class Route:
    """One driving route. ``distance_m``/``duration_s`` are the sums of the per-segment values
    (durations rescaled to the route total), so they match what checkpoint ETAs are built
    from. ``duration_s`` is the car duration; the truck factor is applied later."""

    geometry: RouteGeometry
    distance_m: float
    duration_s: float
    synthetic: bool = False
    via: LatLon | None = None


class RoutingProvider(Protocol):
    name: str

    def fetch_routes(self, waypoints: Sequence[LatLon], *, alternatives: int = 0) -> list[Route]:
        """Routes through ``waypoints`` in order. Raises NoRouteError if there is none."""
        ...


# --- Providers ----------------------------------------------------------------------------


def parse_directions(data: object, service: str) -> list[Route]:
    """Parse an OSRM-format directions response (Mapbox uses the same shape)."""
    if not isinstance(data, dict):
        raise InvalidResponseError(service, "expected a JSON object")
    code = data.get("code")
    if code in _NO_ROUTE_CODES:
        raise NoRouteError(service, str(data.get("message") or "no route between these points"))
    if code != "Ok":
        raise InvalidResponseError(service, f"code {code!r}: {data.get('message', '')}")
    routes_data = data.get("routes")
    if not isinstance(routes_data, list) or not routes_data:
        raise NoRouteError(service, "no route between these points")
    try:
        routes = [_parse_route(r) for r in routes_data]
    except (KeyError, TypeError, ValueError) as exc:
        raise InvalidResponseError(service, f"malformed route: {exc}") from exc
    # Both ends can snap to the same road node (e.g. two places off the same remote road);
    # such a "route" has no length to sample checkpoints along.
    routes = [r for r in routes if r.distance_m > 0]
    if not routes:
        raise NoRouteError(service, "route has zero length")
    return routes


def _parse_route(data: dict[str, object]) -> Route:
    geometry = data["geometry"]
    legs = data["legs"]
    assert isinstance(geometry, dict) and isinstance(legs, list)
    coords = [(float(lon), float(lat)) for lon, lat in geometry["coordinates"]]

    distances: list[float] = []
    durations: list[float] = []
    counts: list[int] = []
    for leg in legs:
        annotation = leg["annotation"]
        leg_dist = [float(d) for d in annotation["distance"]]
        leg_dur = [float(d) for d in annotation["duration"]]
        if len(leg_dist) != len(leg_dur):
            raise ValueError("annotation distance/duration lengths differ")
        distances += leg_dist
        durations += leg_dur
        counts.append(len(leg_dist))

    if len(coords) == len(distances) + 1:
        pass  # the joint between legs appears once
    elif len(coords) == len(distances) + len(counts):
        # Each leg carries its own start vertex: drop the duplicated joint coordinates.
        merged: list[tuple[float, float]] = []
        i = 0
        for n in counts:
            leg_coords = coords[i : i + n + 1]
            merged.extend(leg_coords if not merged else leg_coords[1:])
            i += n + 1
        coords = merged
    else:
        raise ValueError(
            f"{len(coords)} coordinates do not match {len(distances)} annotated segments"
        )

    # Annotation durations leave out turn costs (OSRM docs), so they sum a little short of the
    # route's own duration (~0.2% on Denver -> Chicago). Spread the difference proportionally so
    # checkpoint ETAs add up to the route's ETA.
    route_duration = float(data.get("duration") or 0.0)  # type: ignore[arg-type]
    annotated = sum(durations)
    if route_duration > 0 and annotated > 0:
        scale = route_duration / annotated
        durations = [d * scale for d in durations]

    return Route(
        geometry=RouteGeometry(
            coordinates=tuple(coords), distances_m=tuple(distances), durations_s=tuple(durations)
        ),
        distance_m=sum(distances),
        duration_s=sum(durations),
    )


class _DirectionsClient:
    name = "directions"

    def __init__(
        self,
        *,
        base_url: str,
        user_agent: str,
        transport: httpx.BaseTransport | None,
        timeout_s: float,
        limiter: RateLimiter | None,
        retries: int,
        backoff_s: float,
        sleep: Callable[[float], None],
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._http = httpx.Client(
            transport=transport, timeout=timeout_s, headers={"User-Agent": user_agent}
        )
        self._limiter = limiter
        self._retries = retries
        self._backoff_s = backoff_s
        self._sleep = sleep

    def _url_and_params(
        self, coords: str, alternatives: int
    ) -> tuple[str, dict[str, str]]:  # pragma: no cover - overridden
        raise NotImplementedError

    def fetch_routes(self, waypoints: Sequence[LatLon], *, alternatives: int = 0) -> list[Route]:
        if len(waypoints) < 2:
            raise ValueError("need at least 2 waypoints")
        coords = ";".join(f"{p.lon:.6f},{p.lat:.6f}" for p in waypoints)
        url, params = self._url_and_params(coords, alternatives)
        request = self._http.build_request("GET", url, params=params)
        response = send_with_retries(
            self._http,
            request,
            service=self.name,
            retries=self._retries,
            backoff_s=self._backoff_s,
            limiter=self._limiter,
            sleep=self._sleep,
        )
        # Both services answer "no route" with a 4xx and a JSON body that carries a code.
        return parse_directions(json_body(response, self.name), self.name)


class OSRMProvider(_DirectionsClient):
    name = "osrm"

    def __init__(
        self,
        *,
        base_url: str = OSRM_URL,
        profile: str = "driving",
        user_agent: str = DEFAULT_USER_AGENT,
        transport: httpx.BaseTransport | None = None,
        timeout_s: float = 10.0,
        limiter: RateLimiter | None = OSRM_LIMITER,
        retries: int = DEFAULT_RETRIES,
        backoff_s: float = DEFAULT_BACKOFF_S,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        super().__init__(
            base_url=base_url,
            user_agent=user_agent,
            transport=transport,
            timeout_s=timeout_s,
            limiter=limiter,
            retries=retries,
            backoff_s=backoff_s,
            sleep=sleep,
        )
        self._profile = profile

    def _url_and_params(self, coords: str, alternatives: int) -> tuple[str, dict[str, str]]:
        return f"{self._base_url}/route/v1/{self._profile}/{coords}", {
            "alternatives": str(alternatives) if alternatives > 0 else "false",
            "overview": "full",
            "geometries": "geojson",
            "annotations": "distance,duration",
            "steps": "false",
        }


class MapboxProvider(_DirectionsClient):
    """Mapbox Directions (used only when MAPBOX_TOKEN is set). Returns up to 2 alternatives."""

    name = "mapbox"

    def __init__(
        self,
        token: str,
        *,
        base_url: str = MAPBOX_URL,
        profile: str = "mapbox/driving",
        user_agent: str = DEFAULT_USER_AGENT,
        transport: httpx.BaseTransport | None = None,
        timeout_s: float = 10.0,
        limiter: RateLimiter | None = None,
        retries: int = DEFAULT_RETRIES,
        backoff_s: float = DEFAULT_BACKOFF_S,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not token:
            raise ValueError("Mapbox token is required")
        super().__init__(
            base_url=base_url,
            user_agent=user_agent,
            transport=transport,
            timeout_s=timeout_s,
            limiter=limiter,
            retries=retries,
            backoff_s=backoff_s,
            sleep=sleep,
        )
        self._token = token
        self._profile = profile

    def _url_and_params(self, coords: str, alternatives: int) -> tuple[str, dict[str, str]]:
        return f"{self._base_url}/directions/v5/{self._profile}/{coords}", {
            "alternatives": "true" if alternatives > 0 else "false",
            "overview": "full",
            "geometries": "geojson",
            "annotations": "distance,duration",
            "steps": "false",
            "access_token": self._token,
        }


# --- Geometry helpers ---------------------------------------------------------------------


def _cumulative(distances: Sequence[float]) -> list[float]:
    out = [0.0]
    for d in distances:
        out.append(out[-1] + d)
    return out


def point_at(geometry: RouteGeometry, cumulative: Sequence[float], dist_m: float) -> LatLon:
    """The (interpolated) point ``dist_m`` metres along the route."""
    dist_m = min(max(dist_m, 0.0), cumulative[-1])
    i = min(bisect.bisect_right(cumulative, dist_m) - 1, len(geometry.distances_m) - 1)
    seg = geometry.distances_m[i]
    f = (dist_m - cumulative[i]) / seg if seg > 0 else 0.0
    (lon0, lat0), (lon1, lat1) = geometry.coordinates[i], geometry.coordinates[i + 1]
    return LatLon(lat0 + f * (lat1 - lat0), lon0 + f * (lon1 - lon0))


def offset_waypoints(
    geometry: RouteGeometry, fractions: Sequence[float] = OFFSET_FRACTIONS
) -> list[LatLon]:
    """Waypoints perpendicular to the route at its midpoint, ``fraction x length`` away.

    Order: left then right for each fraction, smallest first. The direction of travel is the
    chord between the points at 45% and 55% of the length, which smooths out local wiggles.
    """
    cumulative = _cumulative(geometry.distances_m)
    total = cumulative[-1]
    if total <= 0:
        return []
    mid = point_at(geometry, cumulative, total / 2)
    before = point_at(geometry, cumulative, total * 0.45)
    after = point_at(geometry, cumulative, total * 0.55)
    if before == after:  # degenerate: fall back to the origin -> destination chord
        start, end = geometry.coordinates[0], geometry.coordinates[-1]
        before, after = LatLon(start[1], start[0]), LatLon(end[1], end[0])

    cos_lat = math.cos(math.radians(mid.lat))
    m_per_deg = math.pi * _EARTH_RADIUS_M / 180
    tx = (after.lon - before.lon) * cos_lat * m_per_deg
    ty = (after.lat - before.lat) * m_per_deg
    norm = math.hypot(tx, ty)
    if norm == 0:
        return []
    nx, ny = -ty / norm, tx / norm  # unit normal, to the left of travel

    points = []
    for fraction in fractions:
        for side in (1, -1):
            d = side * fraction * total
            lat = mid.lat + (ny * d) / m_per_deg
            lon = mid.lon + (nx * d) / (m_per_deg * cos_lat)
            points.append(LatLon(max(-85.0, min(85.0, lat)), lon))
    return points


class _RouteIndex:
    """A route resampled every ``step_m`` metres and hashed into ``tolerance_m`` grid cells."""

    def __init__(self, geometry: RouteGeometry, lon0: float, step_m: float, tolerance_m: float):
        self.tolerance_m = tolerance_m
        self.points = list(_resample(geometry, lon0, step_m))
        self.cells: dict[tuple[int, int], list[tuple[float, float]]] = {}
        for x, y in self.points:
            self.cells.setdefault(self._cell(x, y), []).append((x, y))

    def _cell(self, x: float, y: float) -> tuple[int, int]:
        return (math.floor(x / self.tolerance_m), math.floor(y / self.tolerance_m))

    def near(self, x: float, y: float) -> bool:
        cx, cy = self._cell(x, y)
        tol2 = self.tolerance_m**2
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for px, py in self.cells.get((cx + dx, cy + dy), ()):
                    if (px - x) ** 2 + (py - y) ** 2 <= tol2:
                        return True
        return False

    def share_near(self, other: _RouteIndex) -> float:
        if not self.points:
            return 0.0
        return sum(1 for x, y in self.points if other.near(x, y)) / len(self.points)


def _resample(geometry: RouteGeometry, lon0: float, step_m: float) -> Iterator[tuple[float, float]]:
    """Points every ``step_m`` along the route, in local metres (x east of ``lon0``, y north)."""
    m_per_deg = math.pi * _EARTH_RADIUS_M / 180

    def project(lon: float, lat: float) -> tuple[float, float]:
        return ((lon - lon0) * math.cos(math.radians(lat)) * m_per_deg, lat * m_per_deg)

    coords = geometry.coordinates
    yield project(*coords[0])
    next_at = step_m
    travelled = 0.0
    for i, seg in enumerate(geometry.distances_m):
        while seg > 0 and next_at <= travelled + seg:
            f = (next_at - travelled) / seg
            (lon_a, lat_a), (lon_b, lat_b) = coords[i], coords[i + 1]
            yield project(lon_a + f * (lon_b - lon_a), lat_a + f * (lat_b - lat_a))
            next_at += step_m
        travelled += seg
    yield project(*coords[-1])


def overlap_fraction(
    a: RouteGeometry, b: RouteGeometry, *, step_m: float = 200.0, tolerance_m: float = 300.0
) -> float:
    """Shared length / length of the longer route, in [0, 1]. Symmetric.

    A point of one route counts as shared if the other route passes within ``tolerance_m``.
    """
    lon0 = a.coordinates[0][0]
    ia = _RouteIndex(a, lon0, step_m, tolerance_m)
    ib = _RouteIndex(b, lon0, step_m, tolerance_m)
    return min(ia.share_near(ib), ib.share_near(ia))


# --- Route finder -------------------------------------------------------------------------


class RouteFinder:
    """Up to ``count`` distinct routes: the provider's own alternatives first, then synthetic."""

    def __init__(
        self,
        provider: RoutingProvider,
        *,
        count: int = ROUTE_COUNT,
        offset_fractions: Sequence[float] = OFFSET_FRACTIONS,
        overlap_threshold: float = OVERLAP_THRESHOLD,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.provider = provider
        self.count = count
        self.offset_fractions = tuple(offset_fractions)
        self.overlap_threshold = overlap_threshold
        self._clock = clock

    def find_routes(
        self, origin: LatLon, destination: LatLon, *, deadline: float | None = None
    ) -> list[Route]:
        """Raises NoRouteError if even the direct route fails. May return fewer than ``count``
        routes when no distinct alternative exists (e.g. very short trips); callers warn.

        ``deadline`` (on this finder's monotonic clock) stops synthetic attempts once passed:
        each one is a rate-limited call, and the whole request must finish well inside the
        API gateway timeout.
        """
        accepted: list[Route] = []
        for route in self.provider.fetch_routes([origin, destination], alternatives=self.count):
            self._accept_if_distinct(route, accepted)
            if len(accepted) == self.count:
                return accepted

        for via in offset_waypoints(accepted[0].geometry, self.offset_fractions):
            if deadline is not None and self._clock() >= deadline:
                logger.warning("synthetic routes stopped: time budget used up")
                break
            try:
                routes = self.provider.fetch_routes([origin, via, destination])
            except (NotFoundError, InvalidResponseError) as exc:
                logger.info("synthetic route via %s skipped: %s", via, exc)
                continue
            except (RateLimitedError, UpstreamError) as exc:
                # The service is struggling: stop asking and return what we have.
                logger.warning("synthetic routes stopped: %s", exc)
                break
            candidate = replace(routes[0], synthetic=True, via=via)
            self._accept_if_distinct(candidate, accepted)
            if len(accepted) == self.count:
                break
        return accepted

    def _accept_if_distinct(self, candidate: Route, accepted: list[Route]) -> None:
        for route in accepted:
            overlap = overlap_fraction(candidate.geometry, route.geometry)
            if overlap > self.overlap_threshold:
                logger.info("route dropped: %.0f%% overlap with an accepted route", overlap * 100)
                return
        accepted.append(candidate)
