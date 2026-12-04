import itertools
import math

import pytest

from routing.clients.fixtures import FIXTURES_DIR
from routing.clients.routing_api import parse_directions
from routing.services.geometry import BBox, bbox_of, buffer_bbox, simplify
from routing.tests.clients.helpers import load_fixture

M_PER_DEG = math.pi * 6_371_008.8 / 180


def _offset_m(p: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
    """Distance in metres from p to segment ab (equirectangular, fine for short spans)."""
    k = math.cos(math.radians(a[1])) * M_PER_DEG
    px, py = p[0] * k, p[1] * M_PER_DEG
    ax, ay, bx, by = a[0] * k, a[1] * M_PER_DEG, b[0] * k, b[1] * M_PER_DEG
    dx, dy = bx - ax, by - ay
    seg2 = dx * dx + dy * dy
    t = 0.0 if seg2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg2))
    return math.hypot(px - ax - t * dx, py - ay - t * dy)


def test_straight_line_collapses_to_its_endpoints() -> None:
    line = [(-100.0 + i * 0.001, 40.0) for i in range(1001)]
    assert simplify(line) == [(-100.0, 40.0), (-99.0, 40.0)]


def test_corner_survives() -> None:
    line = [(0.0, 0.0), (0.5, 0.0), (1.0, 0.0), (1.0, 0.5), (1.0, 1.0)]
    assert simplify(line) == [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0)]


def test_two_points_are_kept_and_rounded() -> None:
    assert simplify([(1.123456789, 2.0), (3.0, 4.987654321)]) == [(1.12346, 2.0), (3.0, 4.98765)]


def test_degenerate_route_still_has_two_points() -> None:
    assert simplify([(1.0, 1.0), (1.0, 1.0), (1.0, 1.0)]) == [(1.0, 1.0), (1.0, 1.0)]


def test_recorded_route_shrinks_a_lot_and_stays_within_tolerance() -> None:
    assert (FIXTURES_DIR / "osrm" / "denver_chicago_01.json").exists()
    route = parse_directions(load_fixture("osrm/denver_chicago_01.json")["body"], "osrm")[0]
    full = route.geometry.coordinates
    simple = simplify(full, tolerance_m=50)
    assert len(simple) < len(full) / 10
    assert simple[0] == (round(full[0][0], 5), round(full[0][1], 5))
    assert simple[-1] == (round(full[-1][0], 5), round(full[-1][1], 5))
    # Every original vertex lies near the simplified line (spot-check every 97th vertex).
    for p in full[::97]:
        nearest = min(_offset_m(p, a, b) for a, b in itertools.pairwise(simple))
        assert nearest <= 50 + 2  # tolerance plus 5-decimal rounding (~1 m)


def test_bbox_of_several_lines() -> None:
    box = bbox_of([[(-100.0, 40.0), (-99.0, 41.0)], [(-101.0, 39.5)]])
    assert box == BBox(-101.0, 39.5, -99.0, 41.0)


def test_bbox_of_nothing_fails() -> None:
    with pytest.raises(ValueError):
        bbox_of([])


def test_buffer_grows_by_the_given_miles() -> None:
    box = buffer_bbox(BBox(-100.0, 40.0, -99.0, 41.0), 25)
    d_lat = 25 * 1609.344 / M_PER_DEG
    assert box.south == pytest.approx(40.0 - d_lat, abs=1e-4)
    assert box.north == pytest.approx(41.0 + d_lat, abs=1e-4)
    # Longitude is widened at least as much as the miles require at the widest latitude.
    assert -100.0 - box.west >= d_lat / math.cos(math.radians(41.0)) - 1e-4


def test_buffer_is_clamped_to_valid_coordinates() -> None:
    box = buffer_bbox(BBox(-179.9, 84.9, 179.9, 85.0), 25)
    assert box.west == -180.0 and box.east == 180.0 and box.north == 85.0
