from datetime import UTC, datetime, timedelta

import pytest

from routing.domain.models import (
    Assessment,
    Checkpoint,
    Driver,
    RiskLevel,
    ScoredCheckpoint,
    WeatherSample,
)
from routing.domain.scoring import nearest_forecast_hour, score_checkpoint, score_route

L, M, H, S, NT = (
    RiskLevel.LOW,
    RiskLevel.MODERATE,
    RiskLevel.HIGH,
    RiskLevel.SEVERE,
    RiskLevel.NO_TRAVEL,
)
T0 = datetime(2026, 12, 5, 14, 0, tzinfo=UTC)


def cp(mile: float, level: RiskLevel | None, *drivers: Driver) -> ScoredCheckpoint:
    checkpoint = Checkpoint(lat=40.0, lon=-100.0, mile=mile, eta=T0 + timedelta(minutes=mile))
    if level is None:
        return ScoredCheckpoint(checkpoint, None, None)
    weather = WeatherSample(T0, wind_mph=0, gust_mph=None, rain_in_hr=0, snow_in_hr=0)
    return ScoredCheckpoint(checkpoint, weather, Assessment(level, drivers))


@pytest.mark.parametrize(
    ("eta", "expected"),
    [
        (datetime(2026, 12, 5, 14, 0, tzinfo=UTC), datetime(2026, 12, 5, 14, tzinfo=UTC)),
        (datetime(2026, 12, 5, 14, 29, 59, tzinfo=UTC), datetime(2026, 12, 5, 14, tzinfo=UTC)),
        (datetime(2026, 12, 5, 14, 30, tzinfo=UTC), datetime(2026, 12, 5, 15, tzinfo=UTC)),
        (datetime(2026, 12, 5, 23, 45, tzinfo=UTC), datetime(2026, 12, 6, 0, tzinfo=UTC)),
    ],
)
def test_nearest_forecast_hour(eta: datetime, expected: datetime) -> None:
    assert nearest_forecast_hour(eta) == expected


def test_nearest_forecast_hour_converts_to_utc() -> None:
    from datetime import timezone

    denver = timezone(timedelta(hours=-7))
    assert nearest_forecast_hour(datetime(2026, 12, 5, 7, 10, tzinfo=denver)) == datetime(
        2026, 12, 5, 14, tzinfo=UTC
    )


def test_score_checkpoint_with_weather() -> None:
    checkpoint = Checkpoint(lat=40, lon=-100, mile=0, eta=T0)
    sample = WeatherSample(T0, wind_mph=40, gust_mph=58, rain_in_hr=0, snow_in_hr=0)
    scored = score_checkpoint(checkpoint, sample, load_lbs=45_000)
    assert scored.level is S
    assert scored.weather == sample


def test_checkpoint_beyond_forecast_horizon_is_unknown() -> None:
    checkpoint = Checkpoint(lat=40, lon=-100, mile=900, eta=T0 + timedelta(days=17))
    scored = score_checkpoint(checkpoint, None, load_lbs=45_000)
    assert scored.is_unknown
    assert scored.level is None


def test_scored_checkpoint_requires_both_or_neither() -> None:
    checkpoint = Checkpoint(lat=40, lon=-100, mile=0, eta=T0)
    with pytest.raises(ValueError):
        ScoredCheckpoint(checkpoint, None, Assessment(L, ()))


def test_segment_takes_the_worse_endpoint() -> None:
    risk = score_route([cp(0, L), cp(10, H), cp(20, L), cp(25, M)])
    assert risk.miles(H) == pytest.approx(20)  # 0-10 and 10-20
    assert risk.miles(M) == pytest.approx(5)  # 20-25
    assert risk.miles(L) == 0
    assert risk.total_miles == pytest.approx(25)


def test_all_levels_present_in_miles_per_level() -> None:
    risk = score_route([cp(0, L), cp(10, L)])
    assert set(risk.miles_per_level) == set(RiskLevel)
    assert risk.miles(L) == pytest.approx(10)


def test_average_is_distance_weighted() -> None:
    # 10 mi at High (2) + 40 mi at Low (0) -> 20 / 50 = 0.4. A plain mean would give 1.0.
    risk = score_route([cp(0, H), cp(10, L), cp(50, L)])
    assert risk.avg_risk == pytest.approx(0.4)


def test_blocked_when_any_no_travel_mile() -> None:
    risk = score_route([cp(0, L), cp(10, NT), cp(20, L)])
    assert risk.blocked
    assert risk.miles(NT) == pytest.approx(20)


def test_not_blocked_at_severe() -> None:
    risk = score_route([cp(0, S), cp(10, S)])
    assert not risk.blocked


def test_no_travel_at_destination_blocks() -> None:
    risk = score_route([cp(0, L), cp(10, L), cp(13, NT)])
    assert risk.blocked
    assert risk.miles(NT) == pytest.approx(3)


def test_unknown_segment_when_either_endpoint_unknown() -> None:
    # 0-10 known (Low), 10-20 and 20-30 touch the unknown checkpoint at mile 20.
    risk = score_route([cp(0, L), cp(10, L), cp(20, None), cp(30, H)])
    assert risk.unknown_miles == pytest.approx(20)
    assert risk.unknown_checkpoints == 1
    assert risk.miles(L) == pytest.approx(10)
    assert risk.miles(H) == 0  # the High endpoint only borders an unknown segment
    assert sum(risk.miles_per_level.values()) + risk.unknown_miles == pytest.approx(30)


def test_unknown_miles_are_excluded_from_average() -> None:
    risk = score_route([cp(0, H), cp(10, H), cp(20, None)])
    assert risk.avg_risk == pytest.approx(2.0)


def test_tail_beyond_horizon() -> None:
    # A long trip: the last checkpoints are past the forecast horizon.
    risk = score_route([cp(0, M), cp(50, M), cp(100, None), cp(120, None)])
    assert risk.unknown_miles == pytest.approx(70)
    assert risk.unknown_checkpoints == 2
    assert risk.avg_risk == pytest.approx(1.0)
    assert not risk.blocked


def test_all_unknown_has_no_average() -> None:
    risk = score_route([cp(0, None), cp(10, None)])
    assert risk.avg_risk is None
    assert risk.unknown_miles == pytest.approx(10)


def test_needs_two_checkpoints() -> None:
    with pytest.raises(ValueError):
        score_route([cp(0, L)])


def test_miles_must_not_decrease() -> None:
    with pytest.raises(ValueError):
        score_route([cp(0, L), cp(10, L), cp(5, L)])


W, R, SN, LD = Driver.WIND, Driver.RAIN, Driver.SNOW, Driver.LOAD


def test_driver_miles_follow_the_endpoint_that_set_the_level() -> None:
    # 0-10: High from the rain endpoint. 10-20: Moderate (wind at 20 is the worse end).
    # 20-30: Moderate from both ends (wind and snow).
    risk = score_route([cp(0, H, R), cp(10, L), cp(20, M, W), cp(30, M, SN)])
    assert risk.driver_miles[H] == {R: pytest.approx(10)}
    assert risk.driver_miles[M] == {W: pytest.approx(20), SN: pytest.approx(10)}
    assert risk.dominant_drivers(M) == (W,)
    assert risk.dominant_drivers(H) == (R,)
    assert risk.dominant_drivers(S) == ()


def test_dominant_drivers_keep_ties_in_driver_order() -> None:
    risk = score_route([cp(0, M, SN), cp(10, L), cp(20, M, R)])
    assert risk.dominant_drivers(M) == (R, SN)


def test_load_driver_is_tracked_with_wind() -> None:
    risk = score_route([cp(0, S, W, LD), cp(15, L)])
    assert risk.dominant_drivers(S) == (W, LD)


def test_unknown_segments_have_no_driver_miles() -> None:
    risk = score_route([cp(0, H, R), cp(10, None), cp(20, H, R)])
    assert risk.driver_miles == {}


def test_end_segments_and_no_travel_checkpoints_are_recorded() -> None:
    cps = [cp(0, M, Driver.WIND), cp(10, L), cp(30, NT, Driver.WIND), cp(36, NT, Driver.WIND)]
    risk = score_route(cps)
    assert risk.first_segment is not None and risk.last_segment is not None
    assert (risk.first_segment.endpoint, risk.first_segment.level) == (cps[0], M)
    assert (risk.first_segment.miles, risk.first_segment.index) == (10, 0)
    assert (risk.last_segment.endpoint, risk.last_segment.level) == (cps[-1], NT)
    assert (risk.last_segment.miles, risk.last_segment.index) == (6, 2)
    assert risk.no_travel_checkpoints == 2


def test_one_segment_is_both_ends() -> None:
    risk = score_route([cp(0, L), cp(5, H, Driver.RAIN)])
    assert risk.first_segment is not None and risk.last_segment is not None
    assert risk.first_segment.index == risk.last_segment.index == 0
    assert risk.last_segment.level is H
