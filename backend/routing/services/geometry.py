"""Display geometry: polyline simplification and corridor bounding boxes."""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from typing import NamedTuple

_M_PER_DEG = math.pi * 6_371_008.8 / 180
METERS_PER_MILE = 1609.344
MAX_LAT = 85.0

Coord = tuple[float, float]  # (lon, lat)


class BBox(NamedTuple):
    west: float
    south: float
    east: float
    north: float

    def as_list(self) -> list[float]:
        return [self.west, self.south, self.east, self.north]


def simplify(coords: Sequence[Coord], tolerance_m: float = 50.0, decimals: int = 5) -> list[Coord]:
    """Douglas-Peucker on a local equirectangular projection, then rounded coordinates.

    A 1,000 mi OSRM route has tens of thousands of vertices; the map needs a few thousand.
    Endpoints are always kept. Iterative, so long routes cannot hit the recursion limit.
    """
    n = len(coords)
    if n <= 2:
        return [(round(lon, decimals), round(lat, decimals)) for lon, lat in coords]

    lat0 = math.radians(sum(lat for _, lat in coords) / n)
    kx = math.cos(lat0) * _M_PER_DEG
    xy = [(lon * kx, lat * _M_PER_DEG) for lon, lat in coords]
    tol2 = tolerance_m**2

    keep = [False] * n
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    while stack:
        first, last = stack.pop()
        (ax, ay), (bx, by) = xy[first], xy[last]
        dx, dy = bx - ax, by - ay
        seg2 = dx * dx + dy * dy
        worst, worst_d2 = -1, tol2
        for i in range(first + 1, last):
            px, py = xy[i]
            if seg2 == 0:
                d2 = (px - ax) ** 2 + (py - ay) ** 2
            else:
                t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg2))
                d2 = (px - ax - t * dx) ** 2 + (py - ay - t * dy) ** 2
            if d2 > worst_d2:
                worst, worst_d2 = i, d2
        if worst != -1:
            keep[worst] = True
            stack += [(first, worst), (worst, last)]

    out: list[Coord] = []
    for (lon, lat), kept in zip(coords, keep, strict=True):
        if kept:
            point = (round(lon, decimals), round(lat, decimals))
            if not out or out[-1] != point:
                out.append(point)
    if len(out) == 1:  # a route shorter than the rounding step
        out.append(out[0])
    return out


def bbox_of(lines: Iterable[Sequence[Coord]]) -> BBox:
    lons: list[float] = []
    lats: list[float] = []
    for line in lines:
        for lon, lat in line:
            lons.append(lon)
            lats.append(lat)
    if not lons:
        raise ValueError("no coordinates")
    return BBox(min(lons), min(lats), max(lons), max(lats))


def buffer_bbox(box: BBox, miles: float) -> BBox:
    """Grow ``box`` by ``miles`` on every side (longitude scaled at the box's widest latitude)."""
    d_lat = miles * METERS_PER_MILE / _M_PER_DEG
    widest = max(abs(box.south), abs(box.north)) + d_lat
    cos_lat = max(math.cos(math.radians(min(widest, MAX_LAT))), 0.05)
    d_lon = d_lat / cos_lat
    return BBox(
        round(max(box.west - d_lon, -180.0), 4),
        round(max(box.south - d_lat, -MAX_LAT), 4),
        round(min(box.east + d_lon, 180.0), 4),
        round(min(box.north + d_lat, MAX_LAT), 4),
    )
