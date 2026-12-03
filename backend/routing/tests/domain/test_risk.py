import math
from collections.abc import Callable

import pytest

from routing.domain.models import Driver, RiskLevel
from routing.domain.risk import (
    apply_load_rules,
    assess,
    classify_rain,
    classify_snow,
    classify_wind,
)

L, M, H, S, NT = (
    RiskLevel.LOW,
    RiskLevel.MODERATE,
    RiskLevel.HIGH,
    RiskLevel.SEVERE,
    RiskLevel.NO_TRAVEL,
)


@pytest.mark.parametrize(
    ("mph", "expected"),
    [
        (0, L),
        (24.9, L),
        (24.999, L),
        (25, M),
        (34.9, M),
        (35, H),
        (44.9, H),
        (45, S),
        (54.9, S),
        (54.999, S),
        (55, NT),
        (80, NT),
    ],
)
def test_classify_wind_boundaries(mph: float, expected: RiskLevel) -> None:
    assert classify_wind(mph) is expected


@pytest.mark.parametrize(
    ("in_hr", "expected"),
    [
        (0, L),
        (0.0999, L),
        (0.10, M),
        (0.2499, M),
        (0.25, H),
        (0.4999, H),
        (0.50, S),
        (0.9999, S),
        (1.00, S),  # No Travel is strictly > 1.00
        (1.0001, NT),
        (3, NT),
    ],
)
def test_classify_rain_boundaries(in_hr: float, expected: RiskLevel) -> None:
    assert classify_rain(in_hr) is expected


@pytest.mark.parametrize(
    ("in_hr", "expected"),
    [
        (0, L),
        (0.4999, L),
        (0.5, M),
        (0.9999, M),
        (1.0, H),
        (1.9999, H),
        (2.0, S),
        (2.9999, S),
        (3.0, S),  # No Travel is strictly > 3.0
        (3.0001, NT),
        (10, NT),
    ],
)
def test_classify_snow_boundaries(in_hr: float, expected: RiskLevel) -> None:
    assert classify_snow(in_hr) is expected


@pytest.mark.parametrize("fn", [classify_wind, classify_rain, classify_snow])
@pytest.mark.parametrize("bad", [-0.1, math.nan, math.inf])
def test_classifiers_reject_invalid_values(fn: Callable[[float], RiskLevel], bad: float) -> None:
    with pytest.raises(ValueError):
        fn(bad)


@pytest.mark.parametrize(
    ("wind", "load", "expected"),
    [
        # wind >= 55: No Travel for any load
        (55, 1, NT),
        (60, 80_000, NT),
        # wind 45-54 and load > 30,000: No Travel
        (45, 30_000, S),
        (45, 30_001, NT),
        (54.9, 30_000, S),
        (54.9, 30_001, NT),
        # wind 35-44 and load > 40,000: Severe
        (35, 40_000, H),
        (35, 40_001, S),
        (44.9, 40_000, H),
        (44.9, 40_001, S),
        # a heavy load just below the 35 mph band changes nothing
        (34.9, 80_000, M),
        # in the 35-44 band, a load over 30,000 (but not 40,000) changes nothing
        (40, 35_000, H),
        (40, 45_000, S),
    ],
)
def test_load_rules_edges(wind: float, load: float, expected: RiskLevel) -> None:
    assert assess(wind, 0, 0, load).level is expected


def test_load_rules_never_lower_the_level() -> None:
    # Already No Travel (e.g. from rain); calm wind and a light load leave it there.
    assert apply_load_rules(NT, wind_mph=10, load_lbs=1_000) is NT
    # Already Severe; the 35-44 rule also gives Severe: unchanged.
    assert apply_load_rules(S, wind_mph=40, load_lbs=45_000) is S
    # Already No Travel; the 35-44 rule would give only Severe: stays No Travel.
    assert apply_load_rules(NT, wind_mph=40, load_lbs=45_000) is NT


@pytest.mark.parametrize("load", [0, -1, math.nan])
def test_load_must_be_positive(load: float) -> None:
    with pytest.raises(ValueError):
        assess(10, 0, 0, load)


def test_worst_of_wind_rain_snow() -> None:
    a = assess(wind_mph=26, rain_in_hr=0.3, snow_in_hr=0.6, load_lbs=10_000)
    assert a.level is H
    assert a.drivers == (Driver.RAIN,)


def test_all_low_has_no_drivers() -> None:
    a = assess(5, 0, 0, 10_000)
    assert a.level is L
    assert a.drivers == ()


def test_ties_list_every_driver_in_fixed_order() -> None:
    a = assess(wind_mph=46, rain_in_hr=0.6, snow_in_hr=2.5, load_lbs=10_000)
    assert a.level is S
    assert a.drivers == (Driver.WIND, Driver.RAIN, Driver.SNOW)


def test_load_driver_added_when_load_rule_sets_the_level() -> None:
    a = assess(wind_mph=40, rain_in_hr=0, snow_in_hr=0, load_lbs=45_000)
    assert a.level is S
    assert a.drivers == (Driver.WIND, Driver.LOAD)


def test_load_driver_shares_with_weather_driver() -> None:
    # Load raises wind to Severe; snow is Severe on its own.
    a = assess(wind_mph=40, rain_in_hr=0, snow_in_hr=2.5, load_lbs=45_000)
    assert a.level is S
    assert a.drivers == (Driver.WIND, Driver.SNOW, Driver.LOAD)


def test_load_rule_not_a_driver_when_weather_is_worse() -> None:
    # Load raises wind to Severe but rain is No Travel: rain alone drives it.
    a = assess(wind_mph=40, rain_in_hr=1.5, snow_in_hr=0, load_lbs=45_000)
    assert a.level is NT
    assert a.drivers == (Driver.RAIN,)


def test_wind_no_travel_without_load_rule_has_no_load_driver() -> None:
    a = assess(wind_mph=55, rain_in_hr=0, snow_in_hr=0, load_lbs=50_000)
    assert a.level is NT
    assert a.drivers == (Driver.WIND,)
