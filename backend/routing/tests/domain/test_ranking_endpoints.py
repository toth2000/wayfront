"""Routes share their origin and destination: the stretches touching them must not decide."""

from datetime import UTC, datetime, timedelta

from routing.domain.models import Checkpoint, RiskLevel, RouteOption, WeatherSample
from routing.domain.ranking import comparable, compare_routes, recommend
from routing.domain.scoring import score_checkpoint, score_route

T0 = datetime(2026, 12, 10, 14, 0, tzinfo=UTC)
LOAD = 35_000

CALM = (10.0, 0.0, 0.0)
GALE = (47.0, 0.0, 0.0)  # 45-54 mph with more than 30,000 lb: No Travel
HIGH_WIND = (38.0, 0.0, 0.0)  # High at this load (Severe only above 40,000 lb)
SEVERE_RAIN = (10.0, 0.6, 0.0)
BREEZY = (28.0, 0.0, 0.0)  # Moderate
NO_FORECAST = None

Weather = tuple[float, float, float] | None


def route(
    route_id: str, stops: list[tuple[float, Weather]], minutes: float, load: float = LOAD
) -> RouteOption:
    """``stops`` are (mile, weather) from origin to destination."""
    scored = []
    for mile, weather in stops:
        eta = T0 + timedelta(minutes=minutes * mile / stops[-1][0])
        sample = None if weather is None else WeatherSample(eta, weather[0], None, *weather[1:])
        scored.append(score_checkpoint(Checkpoint(41.0, -72.0, mile, eta), sample, load))
    return RouteOption(route_id, f"Route {route_id}", minutes * 60, score_route(scored))


def to_montauk(route_id: str, last_gap: float, minutes: float) -> RouteOption:
    """NYC to Montauk: calm every 10 mi, then ``last_gap`` miles to a gale at Montauk."""
    regular = [(float(m), CALM) for m in range(0, 101, 10)]
    return route(route_id, [*regular, (100 + last_gap, GALE)], minutes)


def test_nyc_to_montauk_end_stretch_length_does_not_decide() -> None:
    # Only Montauk itself is No Travel. The last stretches are 16, 8 and 11 mi purely from
    # checkpoint spacing; before, B won on "8 vs 16 No Travel miles" despite being slower.
    a = to_montauk("A", 16, minutes=160)
    b = to_montauk("B", 8, minutes=175)
    c = to_montauk("C", 11, minutes=190)
    assert [round(o.risk.miles(RiskLevel.NO_TRAVEL)) for o in (a, b, c)] == [16, 8, 11]

    rec = recommend([b, c, a], origin="New York, NY", destination="Montauk, NY")

    assert [o.route_id for o in rec.ranked] == ["A", "B", "C"]
    assert rec.reasons == [
        "Montauk, NY itself has No Travel conditions (wind 47 mph at this load) at your "
        "arrival time on every route; consider a later departure.",
        "Route A and Route B have the same weather risk; Route A is 15 min faster.",
        "Route A and Route C have the same weather risk; Route A is 30 min faster.",
        "The last stretch into Montauk, NY is No Travel on every route because of Montauk, NY "
        "itself, so its miles are not compared: their number depends only on where the "
        "nearest checkpoint falls.",
    ]
    # Displayed miles are untouched.
    assert a.risk.miles(RiskLevel.NO_TRAVEL) == 16


def test_result_does_not_depend_on_input_order() -> None:
    routes = [to_montauk("A", 16, 160), to_montauk("B", 8, 175), to_montauk("C", 11, 190)]
    for order in ([0, 1, 2], [2, 1, 0], [1, 0, 2]):
        rec = recommend([routes[i] for i in order], destination="Montauk, NY")
        assert [o.route_id for o in rec.ranked] == ["A", "B", "C"]


def test_risk_away_from_the_ends_still_decides() -> None:
    a = route("A", [(0, CALM), (50, HIGH_WIND), (100, CALM), (116, GALE)], minutes=160)
    b = route("B", [(0, CALM), (50, CALM), (100, CALM), (108, GALE)], minutes=200)
    rec = recommend([a, b], destination="Montauk, NY")
    assert rec.winner.route_id == "B"
    assert rec.reasons[1] == (
        "Route B avoids 100 High miles of wind on Route A; Route B is 40 min slower."
    )


def test_stretch_raised_by_the_routes_own_checkpoint_is_still_compared() -> None:
    # The destination is only Moderate; A's last stretch is Severe because of A's own last
    # checkpoint, which is a real difference between the roads.
    a = route("A", [(0, CALM), (100, SEVERE_RAIN), (110, BREEZY)], minutes=150)
    b = route("B", [(0, CALM), (100, CALM), (112, BREEZY)], minutes=180)
    assert compare_routes(b, a) < 0
    assert recommend([a, b]).winner.route_id == "B"


def test_different_levels_at_the_shared_end_are_compared() -> None:
    # Arriving at different hours: a gale at A's arrival, only a breeze at B's.
    a = route("A", [(0, CALM), (100, CALM), (108, GALE)], minutes=120)
    b = route("B", [(0, CALM), (100, CALM), (116, BREEZY)], minutes=180)
    rec = recommend([a, b], destination="Montauk, NY")
    assert rec.winner.route_id == "B"
    assert not any("itself" in r for r in rec.reasons)


def test_shared_end_is_left_out_of_the_average_too() -> None:
    a = to_montauk("A", 16, 160)
    b = to_montauk("B", 8, 175)
    a2, b2 = comparable(a, b)
    assert a2.risk.avg_risk == b2.risk.avg_risk == 0
    assert a2.risk.miles(RiskLevel.NO_TRAVEL) == b2.risk.miles(RiskLevel.NO_TRAVEL) == 0
    assert a.risk.avg_risk is not None and a.risk.avg_risk > 0


def test_dangerous_origin_names_the_departure_time() -> None:
    a = route("A", [(0, SEVERE_RAIN), (10, CALM), (100, CALM)], minutes=100)
    b = route("B", [(0, SEVERE_RAIN), (7, CALM), (110, CALM)], minutes=120)
    rec = recommend([a, b], origin="Denver, CO")
    assert rec.reasons[0] == (
        "Denver, CO itself has Severe conditions (rain 0.60 in/hr) at your departure time on "
        "every route; consider a later departure."
    )
    assert rec.winner.route_id == "A"


def test_other_no_travel_on_the_winner_keeps_the_general_warning() -> None:
    a = route("A", [(0, CALM), (50, GALE), (100, CALM), (116, GALE)], minutes=160)
    b = route("B", [(0, CALM), (50, GALE), (60, GALE), (100, CALM), (108, GALE)], minutes=150)
    reasons = recommend([a, b], destination="Montauk, NY").reasons
    assert reasons[0].startswith("Montauk, NY itself has No Travel conditions")
    assert reasons[1].startswith("Every route crosses No Travel conditions")


def test_mixed_severe_and_no_travel_at_the_end_says_or_worse() -> None:
    a = route("A", [(0, CALM), (100, CALM), (108, GALE)], minutes=120)
    b = route("B", [(0, CALM), (100, CALM), (116, SEVERE_RAIN)], minutes=180)
    reasons = recommend([a, b], destination="Montauk, NY").reasons
    assert reasons[0].startswith("Montauk, NY itself has Severe or worse conditions")


def test_shared_unknown_end_is_not_compared() -> None:
    a = route("A", [(0, CALM), (100, CALM), (120, NO_FORECAST)], minutes=120)
    b = route("B", [(0, CALM), (100, CALM), (105, NO_FORECAST)], minutes=150)
    rec = recommend([b, a], destination="Bangor, ME")
    assert rec.winner.route_id == "A"
    assert any("Bangor, ME is without a forecast on every route" in r for r in rec.reasons)


def test_route_with_no_checkpoint_between_the_ends() -> None:
    # One segment is both the first and the last stretch: it is dropped once, not twice.
    a = route("A", [(0, GALE), (9, GALE)], minutes=15)
    b = route("B", [(0, GALE), (10, GALE)], minutes=20)
    a2, _ = comparable(a, b)
    assert a2.risk.miles(RiskLevel.NO_TRAVEL) == 0
    assert a2.risk.total_miles == 0
    assert recommend([b, a]).winner.route_id == "A"


def test_single_route_still_gets_the_endpoint_warning() -> None:
    reasons = recommend([to_montauk("A", 16, 160)], destination="Montauk, NY").reasons
    assert reasons == [
        "Montauk, NY itself has No Travel conditions (wind 47 mph at this load) at your "
        "arrival time on this route; consider a later departure.",
        "Route A is the only route available.",
    ]


def test_without_place_names_the_ends_are_described() -> None:
    reasons = recommend([to_montauk("A", 16, 160), to_montauk("B", 8, 175)]).reasons
    assert reasons[0].startswith("The destination itself has No Travel conditions")
