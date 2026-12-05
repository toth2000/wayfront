from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from routing.clients.weather_api import nearest_hour
from routing.domain.checkpoints import METERS_PER_MILE, build_checkpoints
from routing.domain.models import RouteGeometry
from routing.domain.scoring import nearest_forecast_hour

DEPART = datetime(2026, 12, 5, 14, 0, tzinfo=UTC)
CHICAGO = ZoneInfo("America/Chicago")


def straight_route(miles: int, seconds_per_mile: float = 60.0) -> RouteGeometry:
    """A due-east line with one vertex per mile; distances are given, not computed."""
    coords = tuple((-100.0 + i * 0.02, 40.0) for i in range(miles + 1))
    return RouteGeometry(
        coordinates=coords,
        distances_m=tuple(METERS_PER_MILE for _ in range(miles)),
        durations_s=tuple(seconds_per_mile for _ in range(miles)),
    )


@pytest.mark.parametrize(
    ("interval", "expected_miles"),
    [
        (10, [0, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100]),
        (25, [0, 25, 50, 75, 100]),
        (50, [0, 50, 100]),
    ],
)
def test_spacing_when_length_is_a_multiple(interval: int, expected_miles: list[int]) -> None:
    cps = build_checkpoints(straight_route(100), interval, DEPART, duration_factor=1.0)
    assert [round(c.mile, 6) for c in cps] == expected_miles


@pytest.mark.parametrize(
    ("interval", "expected_miles"),
    [
        (10, [0, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 103]),
        (25, [0, 25, 50, 75, 100, 103]),
        (50, [0, 50, 100, 103]),
    ],
)
def test_destination_is_always_last(interval: int, expected_miles: list[int]) -> None:
    cps = build_checkpoints(straight_route(103), interval, DEPART, duration_factor=1.0)
    assert [round(c.mile, 6) for c in cps] == expected_miles


def test_origin_and_destination_coordinates() -> None:
    route = straight_route(103)
    cps = build_checkpoints(route, 25, DEPART)
    assert (cps[0].lon, cps[0].lat) == route.coordinates[0]
    assert (cps[-1].lon, cps[-1].lat) == route.coordinates[-1]
    assert cps[0].eta == DEPART


def test_route_shorter_than_interval_has_only_origin_and_destination() -> None:
    cps = build_checkpoints(straight_route(7), 50, DEPART)
    assert [round(c.mile, 6) for c in cps] == [0, 7]


def test_eta_applies_truck_duration_factor() -> None:
    # 60 s per mile for the car; the truck takes 10% longer.
    cps = build_checkpoints(straight_route(100), 50, DEPART, duration_factor=1.10)
    assert cps[1].eta == DEPART + timedelta(seconds=50 * 60 * 1.10)
    assert cps[2].eta == DEPART + timedelta(seconds=100 * 60 * 1.10)


@pytest.mark.parametrize(
    ("depart", "arrival_utc", "arrival_local"),
    [
        # Clocks jump 02:00 CST -> 03:00 CDT: 3 h of driving ends at 04:30 local.
        (
            datetime(2027, 3, 14, 0, 30, tzinfo=CHICAGO),
            datetime(2027, 3, 14, 9, 30, tzinfo=UTC),
            "2027-03-14T04:30:00-05:00",
        ),
        # Clocks fall 02:00 CDT -> 01:00 CST: 3 h of driving ends at 02:30 local.
        (
            datetime(2027, 11, 7, 0, 30, tzinfo=CHICAGO),
            datetime(2027, 11, 7, 8, 30, tzinfo=UTC),
            "2027-11-07T02:30:00-06:00",
        ),
    ],
)
def test_eta_counts_real_hours_across_a_dst_change(
    depart: datetime, arrival_utc: datetime, arrival_local: str
) -> None:
    cps = build_checkpoints(straight_route(180), 50, depart, duration_factor=1.0)
    arrival = cps[-1].eta
    assert arrival == arrival_utc
    assert arrival.isoformat() == arrival_local
    assert arrival.tzinfo is CHICAGO


def test_forecast_hour_after_a_dst_change_matches_real_utc_time() -> None:
    depart = datetime(2027, 3, 14, 0, 30, tzinfo=CHICAGO)  # 06:30Z
    cps = build_checkpoints(straight_route(180), 50, depart, duration_factor=1.0)
    after_change = next(c for c in cps if round(c.mile, 6) == 150)  # 2.5 h in: 09:00Z, 04:00 CDT
    assert after_change.eta.isoformat() == "2027-03-14T04:00:00-05:00"
    expected = datetime(2027, 3, 14, 9, tzinfo=UTC)
    assert nearest_forecast_hour(after_change.eta) == expected
    assert nearest_hour(after_change.eta) == expected


def test_eta_without_a_dst_change_is_unchanged() -> None:
    depart = datetime(2026, 12, 7, 6, 0, tzinfo=CHICAGO)
    route = straight_route(1000)
    # With no DST change, plain aware arithmetic in the local zone is the reference.
    elapsed = [c.eta - DEPART for c in build_checkpoints(route, 10, DEPART)]
    local = build_checkpoints(route, 10, depart)
    assert [c.eta.isoformat() for c in local] == [(depart + e).isoformat() for e in elapsed]
    assert all(c.eta.tzinfo is CHICAGO for c in local)


def test_position_and_eta_are_interpolated_inside_a_segment() -> None:
    # Two long segments: 30 mi in 1800 s, then 30 mi in 3600 s.
    route = RouteGeometry(
        coordinates=((-100.0, 40.0), (-99.0, 40.0), (-99.0, 41.0)),
        distances_m=(30 * METERS_PER_MILE, 30 * METERS_PER_MILE),
        durations_s=(1800.0, 3600.0),
    )
    cps = build_checkpoints(route, 10, DEPART, duration_factor=1.0)
    by_mile = {round(c.mile): c for c in cps}
    assert by_mile[10].lon == pytest.approx(-100.0 + 1 / 3)
    assert by_mile[10].eta == DEPART + timedelta(seconds=600)
    # Mile 40 is a third of the way into the slower second segment.
    assert by_mile[40].lat == pytest.approx(40.0 + 1 / 3)
    assert by_mile[40].eta == DEPART + timedelta(seconds=1800 + 1200)
    assert by_mile[60].eta == DEPART + timedelta(seconds=5400)


def test_zero_length_segments_are_skipped() -> None:
    route = RouteGeometry(
        coordinates=((-100.0, 40.0), (-100.0, 40.0), (-99.0, 40.0)),
        distances_m=(0.0, 20 * METERS_PER_MILE),
        durations_s=(0.0, 1200.0),
    )
    cps = build_checkpoints(route, 10, DEPART, duration_factor=1.0)
    assert [round(c.mile, 6) for c in cps] == [0, 10, 20]
    assert cps[1].lon == pytest.approx(-99.5)


def test_checkpoint_count_for_a_long_trip() -> None:
    cps = build_checkpoints(straight_route(1000), 10, DEPART)
    assert len(cps) == 101


def test_rejects_naive_departure() -> None:
    with pytest.raises(ValueError, match="timezone"):
        build_checkpoints(straight_route(10), 10, datetime(2026, 12, 5, 14, 0))


@pytest.mark.parametrize("interval", [0, -10])
def test_rejects_bad_interval(interval: float) -> None:
    with pytest.raises(ValueError):
        build_checkpoints(straight_route(10), interval, DEPART)


def test_rejects_bad_duration_factor() -> None:
    with pytest.raises(ValueError):
        build_checkpoints(straight_route(10), 10, DEPART, duration_factor=0)


def test_rejects_zero_length_route() -> None:
    route = RouteGeometry(
        coordinates=((-100.0, 40.0), (-100.0, 40.0)), distances_m=(0.0,), durations_s=(0.0,)
    )
    with pytest.raises(ValueError, match="zero length"):
        build_checkpoints(route, 10, DEPART)


def test_geometry_validates_annotation_lengths() -> None:
    with pytest.raises(ValueError):
        RouteGeometry(coordinates=((0.0, 0.0), (1.0, 1.0)), distances_m=(), durations_s=())
