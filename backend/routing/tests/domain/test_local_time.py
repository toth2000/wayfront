from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from routing.domain.local_time import NonexistentLocalTimeError, localize

DENVER = ZoneInfo("America/Denver")
CHICAGO = ZoneInfo("America/Chicago")


def test_wall_time_is_read_in_the_given_zone() -> None:
    departure = localize(datetime(2026, 12, 3, 14, 0), DENVER)
    assert departure.utcoffset() == timedelta(hours=-7)
    assert departure.astimezone(UTC) == datetime(2026, 12, 3, 21, 0, tzinfo=UTC)


def test_same_wall_time_is_a_different_instant_in_another_zone() -> None:
    wall = datetime(2026, 12, 3, 14, 0)
    assert localize(wall, DENVER) - localize(wall, CHICAGO) == timedelta(hours=1)


@pytest.mark.parametrize("minute", [0, 30, 59])
def test_time_in_the_spring_forward_gap_is_rejected(minute: int) -> None:
    # 2027-03-14: Denver clocks jump from 02:00 MST straight to 03:00 MDT.
    with pytest.raises(NonexistentLocalTimeError, match="does not exist in America/Denver"):
        localize(datetime(2027, 3, 14, 2, minute), DENVER)


def test_times_around_the_spring_forward_gap_are_fine() -> None:
    before = localize(datetime(2027, 3, 14, 1, 59), DENVER)
    after = localize(datetime(2027, 3, 14, 3, 0), DENVER)
    assert before.utcoffset() == timedelta(hours=-7)
    assert after.utcoffset() == timedelta(hours=-6)
    assert after.astimezone(UTC) - before.astimezone(UTC) == timedelta(minutes=1)


def test_repeated_fall_back_time_means_the_first_occurrence() -> None:
    # 2027-11-07: Chicago clocks fall back from 02:00 CDT to 01:00 CST, so 01:30 happens twice.
    departure = localize(datetime(2027, 11, 7, 1, 30), CHICAGO)
    assert departure.tzname() == "CDT"
    assert departure.astimezone(UTC) == datetime(2027, 11, 7, 6, 30, tzinfo=UTC)


def test_aware_input_is_refused() -> None:
    with pytest.raises(ValueError, match="naive"):
        localize(datetime(2026, 12, 3, 14, 0, tzinfo=UTC), DENVER)
