"""Sample checkpoints every N miles along a route polyline, with an ETA at each.

Checkpoints sit at exact multiples of the interval along the route (interpolated inside the
polyline segment that contains them), plus the origin and the destination. The last stretch
may be shorter than the interval. ETA = departure + cumulative car duration x truck factor
(routing APIs only give car durations); duration is interpolated linearly inside a segment.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from routing.domain.local_time import add_elapsed
from routing.domain.models import Checkpoint, RouteGeometry

METERS_PER_MILE = 1609.344
DEFAULT_TRUCK_DURATION_FACTOR = 1.10

# Targets this close to the destination merge into it (floating-point noise, ~1.6 mm).
_EPSILON_M = 1e-3


def build_checkpoints(
    geometry: RouteGeometry,
    interval_miles: float,
    departure: datetime,
    duration_factor: float = DEFAULT_TRUCK_DURATION_FACTOR,
) -> list[Checkpoint]:
    if departure.tzinfo is None or departure.utcoffset() is None:
        raise ValueError("departure must be timezone-aware")
    if interval_miles <= 0:
        raise ValueError("interval_miles must be positive")
    if duration_factor <= 0:
        raise ValueError("duration_factor must be positive")

    total_m = sum(geometry.distances_m)
    if total_m <= 0:
        raise ValueError("route has zero length")

    interval_m = interval_miles * METERS_PER_MILE
    coords = geometry.coordinates

    def make(lon: float, lat: float, dist_m: float, dur_s: float) -> Checkpoint:
        eta = add_elapsed(departure, timedelta(seconds=dur_s * duration_factor))
        return Checkpoint(lat=lat, lon=lon, mile=dist_m / METERS_PER_MILE, eta=eta)

    checkpoints = [make(coords[0][0], coords[0][1], 0.0, 0.0)]

    k = 1
    seg_start_m = 0.0
    seg_start_s = 0.0
    for i, (seg_m, seg_s) in enumerate(
        zip(geometry.distances_m, geometry.durations_s, strict=True)
    ):
        seg_end_m = seg_start_m + seg_m
        while seg_m > 0 and k * interval_m <= seg_end_m and k * interval_m < total_m - _EPSILON_M:
            target_m = k * interval_m
            f = (target_m - seg_start_m) / seg_m
            (lon0, lat0), (lon1, lat1) = coords[i], coords[i + 1]
            checkpoints.append(
                make(
                    lon0 + f * (lon1 - lon0),
                    lat0 + f * (lat1 - lat0),
                    target_m,
                    seg_start_s + f * seg_s,
                )
            )
            k += 1
        seg_start_m = seg_end_m
        seg_start_s += seg_s

    checkpoints.append(make(coords[-1][0], coords[-1][1], total_m, seg_start_s))
    return checkpoints
