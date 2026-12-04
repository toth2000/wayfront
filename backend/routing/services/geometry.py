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
    if len(coords) <= 2:
        return [(round(lon, decimals), round(lat, decimals)) for lon, lat in coords]

    line = _RoundedLine(decimals)
    for point, kept in zip(coords, _keep_mask(coords, tolerance_m), strict=True):
        if kept:
            line.add(point)
    return line.finish()


def display_line(
    coords: Sequence[Coord],
    distances_m: Sequence[float],
    stops_m: Sequence[float],
    stop_coords: Sequence[Coord],
    tolerance_m: float = 50.0,
    decimals: int = 5,
) -> tuple[list[Coord], list[int]]:
    """Simplify a route and insert each stop (checkpoint) as a vertex of the result.

    ``stops_m`` are distances along the route, ascending. Returns the line and the vertex
    index of each stop, so the stretch between two stops is an exact slice of the line and
    can be colored by its risk without guessing where a checkpoint falls after simplifying.
    """
    if len(stops_m) != len(stop_coords):
        raise ValueError("stops_m and stop_coords must have the same length")
    if len(distances_m) != len(coords) - 1:
        raise ValueError("distances_m needs one entry per polyline segment")

    keep = _keep_mask(coords, tolerance_m) if len(coords) > 2 else [True] * len(coords)
    line = _RoundedLine(decimals)
    stop_indices: list[int] = []
    j = 0
    along = 0.0
    for k, (point, kept) in enumerate(zip(coords, keep, strict=True)):
        if k > 0:
            along += distances_m[k - 1]
        if not kept:
            continue
        # A stop at exactly this distance goes first; rounding then merges it with the vertex.
        while j < len(stops_m) and stops_m[j] <= along:
            stop_indices.append(line.add(stop_coords[j]))
            j += 1
        line.add(point)
    while j < len(stops_m):  # float noise past the last vertex
        stop_indices.append(line.add(stop_coords[j]))
        j += 1

    points = line.finish()
    if stop_indices and len(points) == 2 and points[0] == points[1]:
        stop_indices[-1] = 1  # degenerate route: keep the destination at the end
    return points, stop_indices


class _RoundedLine:
    """Rounded coordinates with consecutive duplicates merged."""

    def __init__(self, decimals: int) -> None:
        self.decimals = decimals
        self.points: list[Coord] = []

    def add(self, point: Coord) -> int:
        rounded = (round(point[0], self.decimals), round(point[1], self.decimals))
        if not self.points or self.points[-1] != rounded:
            self.points.append(rounded)
        return len(self.points) - 1

    def finish(self) -> list[Coord]:
        if len(self.points) == 1:  # a route shorter than the rounding step
            self.points.append(self.points[0])
        return self.points


def _keep_mask(coords: Sequence[Coord], tolerance_m: float) -> list[bool]:
    n = len(coords)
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
    return keep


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


# The 48 contiguous states, slightly padded. The routing and weather sources cover them, and
# the app's units and load limits are US rules. Canada and Mexico overlap it at the edges, so
# a point inside is not proof of being in the US: place search also filters by country.
CONTINENTAL_US = BBox(west=-125.0, south=24.3, east=-66.8, north=49.5)


def in_bbox(lat: float, lon: float, box: BBox) -> bool:
    return box.south <= lat <= box.north and box.west <= lon <= box.east
