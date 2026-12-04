import itertools
import math

import pytest

from routing.domain.models import Driver, RiskLevel, RouteOption, RouteRisk
from routing.domain.ranking import (
    AVG_RISK_TIE,
    compare_routes,
    fastest,
    format_duration,
    ranking_key,
    recommend,
)

L, M, H, S, NT = (
    RiskLevel.LOW,
    RiskLevel.MODERATE,
    RiskLevel.HIGH,
    RiskLevel.SEVERE,
    RiskLevel.NO_TRAVEL,
)


def option(
    route_id: str,
    *,
    nt: float = 0,
    severe: float = 0,
    high: float = 0,
    moderate: float = 0,
    unknown: float = 0,
    avg: float | None = 0.5,
    duration_min: float = 600,
    drivers: dict[RiskLevel, dict[Driver, float]] | None = None,
) -> RouteOption:
    miles = {L: 0.0, M: float(moderate), H: float(high), S: float(severe), NT: float(nt)}
    miles[L] = max(0.0, 1000 - sum(miles.values()) - unknown)
    risk = RouteRisk(
        total_miles=1000,
        miles_per_level=miles,
        unknown_miles=unknown,
        unknown_checkpoints=1 if unknown else 0,
        avg_risk=avg,
        blocked=nt > 0,
        driver_miles=drivers or {},
    )
    return RouteOption(route_id, f"Route {route_id}", duration_min * 60, risk)


def winner(*options: RouteOption) -> str:
    return recommend(list(options)).winner.route_id


def test_no_travel_beats_everything() -> None:
    # A has far more Severe and High miles and is slower, but B is blocked.
    a = option("A", severe=300, high=300, avg=2.5, duration_min=900)
    b = option("B", nt=5, avg=0.1, duration_min=500)
    assert winner(a, b) == "A"


def test_blocked_route_ranks_below_unblocked_even_with_zero_no_travel_miles() -> None:
    # B's only No Travel checkpoint sits between two unknown segments, so it has 0 No Travel
    # miles. On every other key it would beat A (fewer Severe/High miles, lower avg, faster).
    a = option("A", severe=50, high=100, avg=1.2, duration_min=700)
    b_risk = RouteRisk(
        total_miles=1000,
        miles_per_level={L: 980.0, M: 0.0, H: 0.0, S: 0.0, NT: 0.0},
        unknown_miles=20,
        unknown_checkpoints=2,
        avg_risk=0.0,
        blocked=True,
    )
    b = RouteOption("B", "Route B", 500 * 60, b_risk)
    rec = recommend([b, a])
    assert rec.winner.route_id == "A"
    assert ranking_key(b) > ranking_key(a)
    assert rec.reasons == [
        "Route A avoids the No Travel conditions that block Route B; Route A is 3 h 20 min slower."
    ]


def test_fewest_severe_miles_first() -> None:
    a = option("A", severe=38, high=0, avg=0.3, duration_min=500)
    b = option("B", severe=0, high=200, avg=1.5, duration_min=700)
    assert winner(a, b) == "B"


def test_high_miles_when_severe_ties() -> None:
    a = option("A", severe=10, high=50, avg=0.2, duration_min=500)
    b = option("B", severe=10, high=20, avg=0.9, duration_min=700)
    assert winner(a, b) == "B"


def test_unknown_miles_when_high_ties() -> None:
    a = option("A", high=20, unknown=80, avg=0.1, duration_min=500)
    b = option("B", high=20, unknown=10, avg=0.9, duration_min=700)
    assert winner(a, b) == "B"


def test_average_risk_when_level_miles_tie() -> None:
    a = option("A", high=20, avg=0.6, duration_min=500)
    b = option("B", high=20, avg=0.4, duration_min=700)
    assert winner(a, b) == "B"


def test_duration_when_risk_ties() -> None:
    a = option("A", high=20, avg=0.4, duration_min=700)
    b = option("B", high=20, avg=0.4, duration_min=650)
    assert winner(a, b) == "B"


def test_route_id_is_the_final_tie_break() -> None:
    a = option("A", high=20, avg=0.4, duration_min=650)
    b = option("B", high=20, avg=0.4, duration_min=650)
    assert winner(b, a) == "A"


def test_tiny_differences_are_treated_as_ties() -> None:
    # 0.04 mi of interpolation noise must not beat a 2-hour time saving.
    a = option("A", severe=38.04, avg=0.4000001, duration_min=600)
    b = option("B", severe=38.0, avg=0.4, duration_min=720)
    assert winner(a, b) == "A"


def test_unknown_average_ranks_last_on_that_key() -> None:
    a = option("A", avg=None, duration_min=500)
    b = option("B", avg=3.9, duration_min=900)
    assert ranking_key(a)[5] == math.inf
    assert winner(a, b) == "B"


def test_result_does_not_depend_on_input_order() -> None:
    routes = [
        option("A", severe=10, duration_min=600),
        option("B", severe=0, high=40, duration_min=650),
        option("C", severe=0, high=40, duration_min=640),
    ]
    for perm in itertools.permutations(routes):
        rec = recommend(list(perm))
        assert [r.route_id for r in rec.ranked] == ["C", "B", "A"]


def test_recommend_needs_at_least_one_route() -> None:
    with pytest.raises(ValueError):
        recommend([])


def test_reason_for_severe_with_time_tradeoff() -> None:
    a = option("A", severe=38, duration_min=600)
    b = option("B", severe=0, duration_min=622)
    assert recommend([a, b]).reasons == [
        "Route B has 0 Severe miles vs 38 on Route A; it is 22 min slower."
    ]


def test_reason_when_winner_is_also_faster() -> None:
    a = option("A", high=120, duration_min=700)
    b = option("B", high=15, duration_min=610)
    assert recommend([a, b]).reasons == [
        "Route B has 15 High miles vs 120 on Route A; it is also 1 h 30 min faster."
    ]


def test_reason_for_blocked_vs_unblocked() -> None:
    a = option("A", nt=42, duration_min=600)
    b = option("B", severe=5, duration_min=600)
    assert recommend([a, b]).reasons == [
        "Route B avoids the No Travel conditions that block Route A; travel time is the same."
    ]


def test_reason_for_blocked_when_winner_is_also_faster() -> None:
    a = option("A", nt=42, duration_min=660)
    b = option("B", severe=5, duration_min=600)
    assert recommend([a, b]).reasons == [
        "Route B avoids the No Travel conditions that block Route A; Route B is also 1 h faster."
    ]


def test_reason_for_no_travel_miles_when_both_blocked() -> None:
    a = option("A", nt=42, duration_min=600)
    b = option("B", nt=7, duration_min=615)
    assert recommend([a, b]).reasons[1] == (
        "Route B has 7 No Travel miles vs 42 on Route A; it is 15 min slower."
    )


def test_reason_for_unknown_miles() -> None:
    a = option("A", unknown=80, duration_min=600)
    b = option("B", unknown=10, duration_min=630)
    assert recommend([a, b]).reasons[0] == (
        "Route B has 10 miles without a forecast vs 80 on Route A; it is 30 min slower."
    )


def test_reason_for_average_risk() -> None:
    a = option("A", high=20, avg=0.62, duration_min=600)
    b = option("B", high=20, avg=0.41, duration_min=605)
    assert recommend([a, b]).reasons == [
        "Route B and Route A have the same No Travel, Severe and High miles; "
        "Route B has lower average risk (0.41 vs 0.62); it is 5 min slower."
    ]


def test_reason_for_duration() -> None:
    a = option("A", high=20, avg=0.4, duration_min=700)
    b = option("B", high=20, avg=0.4, duration_min=655)
    assert recommend([a, b]).reasons == [
        "Route B and Route A have the same weather risk; Route B is 45 min faster."
    ]


def test_reason_for_full_tie() -> None:
    a = option("A", duration_min=600)
    b = option("B", duration_min=600)
    assert recommend([b, a]).reasons == [
        "Route A and Route B are equal on weather risk and travel time; Route A is listed first."
    ]


def test_close_mileages_show_a_decimal() -> None:
    a = option("A", severe=12.4, duration_min=600)
    b = option("B", severe=12.1, duration_min=600)
    assert recommend([a, b]).reasons[0].startswith("Route B has 12.1 Severe miles vs 12.4 on")


def test_one_reason_per_other_route_in_rank_order() -> None:
    a = option("A", severe=50)
    b = option("B", severe=0, high=10)
    c = option("C", severe=0, high=60)
    reasons = recommend([a, b, c]).reasons
    assert len(reasons) == 2
    assert reasons[0].startswith("Route B has 10 High miles vs 60 on Route C")
    assert reasons[1].startswith("Route B has 0 Severe miles vs 50 on Route A")


def test_all_routes_blocked_adds_a_warning_first() -> None:
    a = option("A", nt=40)
    b = option("B", nt=10)
    reasons = recommend([a, b]).reasons
    assert reasons[0] == (
        "Every route crosses No Travel conditions. Do not depart as planned; "
        "Route B has the fewest No Travel miles."
    )
    assert reasons[1].startswith("Route B has 10 No Travel miles vs 40 on Route A")


def test_winner_with_unknown_miles_gets_a_note() -> None:
    a = option("A", severe=30, unknown=60)
    b = option("B", unknown=60)
    reasons = recommend([a, b]).reasons
    assert (
        reasons[-1] == "60 miles of Route B have no forecast yet (ETA beyond the forecast horizon)."
    )


def test_single_route() -> None:
    assert recommend([option("A")]).reasons == ["Route A is the only route available."]


@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        (0, "0 min"),
        (29, "0 min"),
        (31, "1 min"),
        (59 * 60, "59 min"),
        (3600, "1 h"),
        (5400, "1 h 30 min"),
    ],
)
def test_format_duration(seconds: float, text: str) -> None:
    assert format_duration(seconds) == text


# --- Trade-off reasons: a slower winner names what it avoids --------------------------------

W, R, SN, LD = Driver.WIND, Driver.RAIN, Driver.SNOW, Driver.LOAD


def test_slower_winner_on_average_risk_names_the_moderate_rain_miles() -> None:
    a = option("A", moderate=50, avg=0.05, duration_min=600, drivers={M: {R: 50}})
    c = option("C", avg=0.0, duration_min=717)
    assert recommend([a, c]).reasons == [
        "Route C avoids 50 Moderate miles of rain on Route A; Route C is 1 h 57 min slower."
    ]


def test_slower_winner_on_high_miles_names_the_factor() -> None:
    a = option("A", high=30, duration_min=600, drivers={H: {SN: 30, W: 10}})
    b = option("B", high=0, duration_min=640)
    assert recommend([a, b]).reasons == [
        "Route B avoids 30 High miles of snow on Route A; Route B is 40 min slower."
    ]


def test_slower_winner_with_some_miles_of_its_own() -> None:
    a = option("A", high=120, duration_min=600, drivers={H: {W: 120}})
    b = option("B", high=15, duration_min=610)
    assert recommend([a, b]).reasons == [
        "Route B has 15 High miles vs 120 on Route A (wind); Route B is 10 min slower."
    ]


def test_tied_drivers_are_both_named() -> None:
    a = option("A", moderate=40, avg=0.08, duration_min=600, drivers={M: {R: 40, SN: 40}})
    b = option("B", avg=0.0, duration_min=630)
    assert recommend([a, b]).reasons[0] == (
        "Route B avoids 40 Moderate miles of rain and snow on Route A; Route B is 30 min slower."
    )


def test_load_driven_wind_is_named_as_such() -> None:
    a = option("A", high=25, duration_min=600, drivers={H: {W: 25, LD: 25}})
    b = option("B", duration_min=620)
    assert recommend([a, b]).reasons[0] == (
        "Route B avoids 25 High miles of wind at this load on Route A; Route B is 20 min slower."
    )


def test_average_risk_tradeoff_names_the_worst_level_that_differs() -> None:
    a = option("A", high=5, moderate=10, avg=0.3, duration_min=600, drivers={H: {W: 5}})
    b = option("B", high=5, moderate=40, avg=0.2, duration_min=650)
    # High miles tie, so the High line is not the reason; B has more Moderate miles than A,
    # so nothing is "avoided" at a named level: fall back to the average-risk sentence.
    assert "lower average risk" in recommend([a, b]).reasons[0]


def test_tradeoff_without_driver_data_still_names_miles_and_level() -> None:
    a = option("A", moderate=50, avg=0.05, duration_min=600)
    b = option("B", avg=0.0, duration_min=660)
    assert recommend([a, b]).reasons[0] == (
        "Route B avoids 50 Moderate miles on Route A; Route B is 1 h slower."
    )


def test_faster_winner_keeps_the_plain_comparison() -> None:
    a = option("A", moderate=50, avg=0.05, duration_min=700, drivers={M: {R: 50}})
    b = option("B", avg=0.0, duration_min=600)
    assert "lower average risk" in recommend([a, b]).reasons[0]


# --- Average-risk tolerance ---------------------------------------------------------------


def _diluted(
    route_id: str, *, total: float, low: float, moderate: float, avg: float, minutes: float
) -> RouteOption:
    risk = RouteRisk(
        total_miles=total,
        miles_per_level={L: low, M: moderate, H: 0.0, S: 0.0, NT: 0.0},
        unknown_miles=0,
        unknown_checkpoints=0,
        avg_risk=avg,
        blocked=False,
    )
    return RouteOption(route_id, f"Route {route_id}", minutes * 60, risk)


def _with_drivers(risk: RouteRisk, drivers: dict[RiskLevel, dict[Driver, float]]) -> RouteRisk:
    return RouteRisk(
        total_miles=risk.total_miles,
        miles_per_level=risk.miles_per_level,
        unknown_miles=risk.unknown_miles,
        unknown_checkpoints=risk.unknown_checkpoints,
        avg_risk=risk.avg_risk,
        blocked=risk.blocked,
        driver_miles=drivers,
    )


def test_longer_route_cannot_win_by_diluting_its_average_with_low_miles() -> None:
    # Same 150 Moderate miles; C's 100 extra Low miles lower its average from 0.162 to 0.146.
    a = _diluted("A", total=929, low=779, moderate=150, avg=0.162, minutes=18 * 60 + 44)
    c = _diluted("C", total=1029, low=879, moderate=150, avg=0.146, minutes=21 * 60 + 22)
    rec = recommend([c, a])
    assert rec.winner.route_id == "A"
    assert rec.reasons == [
        "Route A and Route C have the same weather risk; Route A is 2 h 38 min faster."
    ]
    assert "0.1" not in rec.reasons[0]


def test_small_average_difference_with_fewer_moderate_miles_names_the_tradeoff() -> None:
    # LA -> NYC: C's extra 409 Low miles dilute away A's 110 Moderate miles of rain.
    a = _diluted("A", total=2794, low=2684, moderate=110, avg=0.04, minutes=2400)
    a = RouteOption(a.route_id, a.name, a.duration_s, _with_drivers(a.risk, {M: {R: 110}}))
    c = _diluted("C", total=3093, low=3093, moderate=0, avg=0.0, minutes=2400 + 6 * 60 + 38)
    for options in ([a, c], [c, a]):
        assert recommend(options).reasons == [
            "Route C avoids 110 Moderate miles (rain), but the overall risk difference is "
            "small, so the faster Route A is recommended; Route C is 6 h 38 min slower."
        ]


def test_small_average_difference_with_some_moderate_miles_on_both() -> None:
    a = option("A", moderate=150, avg=0.15, duration_min=600)
    c = option("C", moderate=40, avg=0.12, duration_min=700)
    assert recommend([a, c]).reasons == [
        "Route C has 40 Moderate miles vs 150 on Route A, but the overall risk difference is "
        "small, so the faster Route A is recommended; Route C is 1 h 40 min slower."
    ]


def test_small_average_difference_with_equal_times_lists_the_first_route() -> None:
    a = option("A", moderate=150, avg=0.15, duration_min=600)
    c = option("C", moderate=40, avg=0.12, duration_min=600)
    assert recommend([c, a]).reasons == [
        "Route C has 40 Moderate miles vs 150 on Route A, but the overall risk difference is "
        "small and travel time is the same; Route A is listed first."
    ]


def test_faster_winner_with_fewer_moderate_miles_says_so() -> None:
    a = option("A", moderate=40, avg=0.12, duration_min=600)
    c = option("C", moderate=150, avg=0.15, duration_min=700)
    assert recommend([a, c]).reasons == [
        "Route A has 40 Moderate miles vs 150 on Route C; it is also 1 h 40 min faster."
    ]


def test_same_weather_risk_only_when_level_miles_match() -> None:
    a = option("A", moderate=150.04, avg=0.15, duration_min=600)
    c = option("C", moderate=150.0, avg=0.12, duration_min=700)
    assert recommend([a, c]).reasons == [
        "Route A and Route C have the same weather risk; Route A is 1 h 40 min faster."
    ]


def test_material_average_difference_still_decides() -> None:
    a = option("A", moderate=150, avg=0.16, duration_min=600)
    b = option("B", moderate=150, avg=0.50, duration_min=500)
    assert recommend([b, a]).reasons == [
        "Route A and Route B have the same No Travel, Severe and High miles; "
        "Route A has lower average risk (0.16 vs 0.50); it is 1 h 40 min slower."
    ]


@pytest.mark.parametrize(
    ("other_avg", "winner_id"),
    [
        (0.2499, "B"),  # 0.0499 apart: a tie, the faster route wins
        (0.25, "A"),  # exactly 0.05 apart: material
        (0.2501, "A"),
        (0.21, "A"),  # 0.21 - 0.16 is 0.04999... in floating point; still exactly 0.05
    ],
)
def test_tolerance_edges(other_avg: float, winner_id: str) -> None:
    low = 0.16 if other_avg == 0.21 else 0.20
    a = option("A", avg=low, duration_min=700)
    b = option("B", avg=other_avg, duration_min=600)
    assert AVG_RISK_TIE == 0.05
    assert winner(a, b) == winner_id
    assert winner(b, a) == winner_id


def test_tolerance_does_not_override_earlier_keys() -> None:
    # Each pair: the first route is slower with a much higher average, yet wins on an
    # earlier key.
    pairs = [
        (option("A", severe=10, avg=0.9, duration_min=900), option("B", nt=1, avg=0.0)),
        (option("A", severe=10, avg=0.9, duration_min=900), option("B", severe=11, avg=0.0)),
        (option("A", high=10, avg=0.9, duration_min=900), option("B", high=11, avg=0.0)),
        (option("A", unknown=10, avg=0.9, duration_min=900), option("B", unknown=11, avg=0.0)),
    ]
    for a, b in pairs:
        assert winner(a, b) == "A"
        assert compare_routes(a, b) < 0 < compare_routes(b, a)


def test_unknown_average_is_never_within_the_tolerance() -> None:
    a = option("A", avg=None, duration_min=500)
    b = option("B", avg=0.01, duration_min=900)
    assert winner(a, b) == "B"


def test_comparator_is_antisymmetric() -> None:
    routes = [
        option("A", avg=0.10, duration_min=600),
        option("B", avg=0.13, duration_min=550),
        option("C", avg=0.40, duration_min=500),
        option("D", high=5, avg=0.0, duration_min=400),
    ]
    for a, b in itertools.permutations(routes, 2):
        assert compare_routes(a, b) == -compare_routes(b, a) != 0


def test_tolerance_ranking_does_not_depend_on_input_order() -> None:
    routes = [
        option("A", avg=0.10, duration_min=600),
        option("B", avg=0.13, duration_min=550),
        option("C", avg=0.40, duration_min=500),
    ]
    for perm in itertools.permutations(routes):
        assert [r.route_id for r in recommend(list(perm)).ranked] == ["B", "A", "C"]


def test_cycle_of_close_averages_is_settled_safety_first_in_any_order() -> None:
    # A ~ B and B ~ C on average risk, but A is clearly safer than C; times run the other way.
    a = option("A", avg=0.00, duration_min=600)
    b = option("B", avg=0.04, duration_min=540)
    c = option("C", avg=0.08, duration_min=480)
    for perm in itertools.permutations([a, b, c]):
        rec = recommend(list(perm))
        assert [r.route_id for r in rec.ranked] == ["A", "B", "C"]
        assert rec.reasons == [
            "Route A and Route B have a similar average risk and Route B is 1 h faster; "
            "Route A is preferred because it has the lowest average risk of the closely "
            "matched routes.",
            "Route A and Route C have the same No Travel, Severe and High miles; "
            "Route A has lower average risk (0.00 vs 0.08); it is 2 h slower.",
        ]


# --- Fastest route ------------------------------------------------------------------------


def test_fastest_route() -> None:
    a = option("A", duration_min=600)
    b = option("B", duration_min=550)
    assert fastest([a, b]).route_id == "B"


def test_fastest_ties_break_by_id() -> None:
    b = option("B", duration_min=600)
    a = option("A", duration_min=600.001)  # under a second apart: a tie
    assert fastest([b, a]).route_id == "A"


def test_fastest_needs_a_route() -> None:
    with pytest.raises(ValueError):
        fastest([])
