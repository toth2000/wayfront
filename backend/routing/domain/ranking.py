"""Rank routes and explain the recommendation in plain sentences.

Routes are compared in this order, lower is better:
    blocked, No Travel mi, Severe mi, High mi, Unknown mi, avg risk, duration, route id

``blocked`` comes first so a blocked route always ranks below every route that is not blocked,
even when it shows 0 No Travel miles (a No Travel checkpoint between two unknown segments).

Miles are compared at 0.1 mi and duration at whole seconds, so interpolation noise cannot
outweigh a real difference further down the order. Average risk only decides when the two
averages differ by at least ``AVG_RISK_TIE``.

All routes share the origin and destination, but the stretch from each end to the nearest
checkpoint has a different length on each route. When that stretch takes its level from the
endpoint itself on both routes being compared, it says nothing about which road is safer, so
it is left out of that comparison (``comparable``). Displayed miles are never changed.
"""

from __future__ import annotations

import dataclasses
import functools
import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from routing.domain.models import (
    Driver,
    EndSegment,
    RiskLevel,
    RouteOption,
    RouteRisk,
    ScoredCheckpoint,
)

End = Literal["first", "last"]

# A distance-weighted average falls whenever Low miles are added, so a longer detour with the
# same risky stretches scores a slightly lower average than the direct road. Differences
# smaller than this are treated as equal risk and travel time decides instead; otherwise a
# route could win just by being longer.
AVG_RISK_TIE = 0.05

RankingKey = tuple[bool, float, float, float, float, float, int, str]

# Positions in RankingKey.
_BLOCKED, _HIGH, _AVG, _DURATION = 0, 3, 5, 6


def ranking_key(option: RouteOption) -> RankingKey:
    """Every ranking field, rounded; ``compare_routes`` adds the average-risk tolerance."""
    risk = option.risk
    avg = math.inf if risk.avg_risk is None else round(risk.avg_risk, 3)
    return (
        risk.blocked,
        round(risk.miles(RiskLevel.NO_TRAVEL), 1),
        round(risk.miles(RiskLevel.SEVERE), 1),
        round(risk.miles(RiskLevel.HIGH), 1),
        round(risk.unknown_miles, 1),
        avg,
        round(option.duration_s),
        option.route_id,
    )


def avg_risk_differs(a: RouteOption, b: RouteOption) -> bool:
    """True when the average risks differ by at least ``AVG_RISK_TIE`` (unknown is worst)."""
    a_avg, b_avg = a.risk.avg_risk, b.risk.avg_risk
    if a_avg is None or b_avg is None:
        return (a_avg is None) != (b_avg is None)
    # Rounded so that e.g. 0.21 - 0.16 counts as exactly 0.05, not 0.04999...
    return round(abs(a_avg - b_avg), 9) >= AVG_RISK_TIE


def _end(risk: RouteRisk, end: End) -> EndSegment | None:
    return risk.first_segment if end == "first" else risk.last_segment


def _from_endpoint(segment: EndSegment) -> bool:
    """The stretch's level is the endpoint's own (not raised by the route's own checkpoint)."""
    return segment.level == segment.endpoint.level


def shared_ends(a: RouteOption, b: RouteOption) -> list[End]:
    """The ends whose stretch takes the same level from the endpoint itself on both routes."""
    shared: list[End] = []
    for end in ("first", "last"):
        ea, eb = _end(a.risk, end), _end(b.risk, end)
        if (
            ea is not None
            and eb is not None
            and ea.endpoint.level == eb.endpoint.level
            and _from_endpoint(ea)
            and _from_endpoint(eb)
        ):
            shared.append(end)
    return shared


def _without(option: RouteOption, ends: Sequence[End]) -> RouteOption:
    risk = option.risk
    found = (_end(risk, end) for end in ends)
    # On a route with no checkpoint between the ends, one segment is both ends: drop it once.
    segments = {s.index: s for s in found if s is not None}.values()
    if not segments:
        return option

    miles = dict(risk.miles_per_level)
    drivers = {level: dict(by) for level, by in risk.driver_miles.items()}
    unknown = risk.unknown_miles
    known = sum(miles.values())
    weighted = 0.0 if risk.avg_risk is None else risk.avg_risk * known
    for seg in segments:
        if seg.level is None:
            unknown -= seg.miles
            continue
        miles[seg.level] -= seg.miles
        known -= seg.miles
        weighted -= seg.level * seg.miles
        assessment = seg.endpoint.assessment
        for d in assessment.drivers if assessment else ():
            by = drivers.get(seg.level, {})
            if d in by:
                by[d] = max(0.0, by[d] - seg.miles)
    adjusted = dataclasses.replace(
        risk,
        total_miles=risk.total_miles - sum(seg.miles for seg in segments),
        miles_per_level={level: max(0.0, m) for level, m in miles.items()},
        unknown_miles=max(0.0, unknown),
        avg_risk=weighted / known if known > 1e-9 else None,
        driver_miles=drivers,
    )
    return dataclasses.replace(option, risk=adjusted)


def comparable(a: RouteOption, b: RouteOption) -> tuple[RouteOption, RouteOption]:
    """``a`` and ``b`` without the end stretches that only reflect checkpoint spacing."""
    ends = shared_ends(a, b)
    return _without(a, ends), _without(b, ends)


def compare_routes(a: RouteOption, b: RouteOption) -> int:
    """Negative if ``a`` ranks better than ``b``, positive if worse, 0 only for the same id."""
    a, b = comparable(a, b)
    ak, bk = ranking_key(a), ranking_key(b)
    if ak[:_AVG] != bk[:_AVG]:
        return -1 if ak[:_AVG] < bk[:_AVG] else 1
    if avg_risk_differs(a, b):
        return -1 if ak[_AVG] < bk[_AVG] else 1
    rest_a, rest_b = ak[_DURATION:], bk[_DURATION:]
    return (rest_a > rest_b) - (rest_a < rest_b)


@dataclass(frozen=True, slots=True)
class Recommendation:
    ranked: tuple[RouteOption, ...]  # best first
    reasons: list[str]

    @property
    def winner(self) -> RouteOption:
        return self.ranked[0]


def recommend(
    options: Sequence[RouteOption], *, origin: str | None = None, destination: str | None = None
) -> Recommendation:
    """Rank ``options``; ``origin``/``destination`` name the trip's ends in the reasons."""
    if not options:
        raise ValueError("need at least one route to recommend")
    # The average-risk tolerance is not transitive: 0.00 ~ 0.04 and 0.04 ~ 0.08, yet 0.00 is
    # clearly safer than 0.08. With travel times running the other way the three routes form a
    # cycle, and a comparison sort would then depend on input order. Ranking by how many
    # routes each one beats is the plain sort order whenever no cycle exists; inside a cycle
    # the strict key (lowest average risk first) settles it, safety-first.
    beats = functools.cmp_to_key(compare_routes)
    wins = [sum(beats(o) < beats(other) for other in options) for o in options]
    order = sorted(range(len(options)), key=lambda i: (-wins[i], ranking_key(options[i])))
    ranked = tuple(options[i] for i in order)
    names: dict[End, str] = {
        "first": origin or "The origin",
        "last": destination or "The destination",
    }
    return Recommendation(ranked=ranked, reasons=_reasons(ranked, names))


_LEVEL_KEYS = (
    (1, "No Travel miles"),
    (2, "Severe miles"),
    (3, "High miles"),
    (4, "miles without a forecast"),
)


def _reasons(ranked: tuple[RouteOption, ...], names: dict[End, str]) -> list[str]:
    best = ranked[0]
    dangerous_ends = [end for end in ("first", "last") if _dangerous_on_every_route(ranked, end)]
    reasons = [_endpoint_warning(ranked, end, names[end]) for end in dangerous_ends]
    if len(ranked) == 1:
        return [*reasons, f"{best.name} is the only route available."]

    if best.risk.blocked and not _blocked_only_at(best, dangerous_ends):
        reasons.append(
            "Every route crosses No Travel conditions. Do not depart as planned; "
            f"{best.name} has the fewest No Travel miles."
        )
    reasons.extend(_compare(*comparable(best, other)) for other in ranked[1:])
    reasons.extend(_end_note(ranked, end, names[end]) for end in _ends_left_out(ranked))
    if best.risk.unknown_miles > 0:
        reasons.append(
            f"{_fmt_one(best.risk.unknown_miles)} miles of {best.name} have no forecast yet "
            "(ETA beyond the forecast horizon)."
        )
    return reasons


def _dangerous_on_every_route(ranked: Sequence[RouteOption], end: End) -> bool:
    for option in ranked:
        segment = _end(option.risk, end)
        level = None if segment is None else segment.endpoint.level
        if level is None or level < RiskLevel.SEVERE:
            return False
    return True


def _blocked_only_at(option: RouteOption, ends: Sequence[End]) -> bool:
    """Every No Travel checkpoint of ``option`` is one of ``ends``."""
    points = {
        id(s.endpoint): s.endpoint
        for s in (_end(option.risk, end) for end in ends)
        if s is not None and s.endpoint.level is RiskLevel.NO_TRAVEL
    }
    return bool(points) and option.risk.no_travel_checkpoints <= len(points)


def _endpoint_warning(ranked: Sequence[RouteOption], end: End, place: str) -> str:
    """E.g. "Montauk, NY itself has No Travel conditions (wind 47 mph at this load) ..."."""
    points = [s.endpoint for o in ranked if (s := _end(o.risk, end)) is not None]
    levels = {p.level for p in points if p.level is not None}
    worst_case = min(levels)
    label = worst_case.label if len(levels) == 1 else f"{worst_case.label} or worse"
    # The weather on the recommended route, which is the one the driver is shown first.
    conditions = _conditions(points[0])
    detail = f" ({conditions})" if conditions else ""
    when = "departure time" if end == "first" else "arrival time"
    every = "on every route" if len(ranked) > 1 else "on this route"
    return (
        f"{place} itself has {label} conditions{detail} at your {when} {every}; "
        "consider a later departure."
    )


def _conditions(point: ScoredCheckpoint) -> str:
    """The factors behind a checkpoint's level, with their values: "wind 47 mph at this load"."""
    if point.weather is None or point.assessment is None:
        return ""
    w, drivers = point.weather, point.assessment.drivers
    parts: list[str] = []
    if Driver.WIND in drivers:
        load = " at this load" if Driver.LOAD in drivers else ""
        parts.append(f"wind {w.wind_mph:.0f} mph{load}")
    if Driver.RAIN in drivers:
        parts.append(f"rain {w.rain_in_hr:.2f} in/hr")
    if Driver.SNOW in drivers:
        parts.append(f"snow {w.snow_in_hr:.1f} in/hr")
    return " and ".join(parts)


def _ends_left_out(ranked: Sequence[RouteOption]) -> list[End]:
    """Ends left out of every comparison with the winner, where that changes a risk count."""
    best, others = ranked[0], ranked[1:]
    out: list[End] = []
    for end in ("first", "last"):
        segment = _end(best.risk, end)
        if segment is None or segment.level is RiskLevel.LOW:
            continue
        if all(end in shared_ends(best, other) for other in others):
            out.append(end)
    return out


def _end_note(ranked: Sequence[RouteOption], end: End, place: str) -> str:
    segment = _end(ranked[0].risk, end)
    assert segment is not None
    level = "without a forecast" if segment.level is None else segment.level.label
    stretch = f"first stretch from {place}" if end == "first" else f"last stretch into {place}"
    return (
        f"The {stretch} is {level} on every route because of {place} itself, so its miles are "
        "not compared: their number depends only on where the nearest checkpoint falls."
    )


def _compare(best: RouteOption, other: RouteOption) -> str:
    bk, ok = ranking_key(best), ranking_key(other)
    time = _time_clause(best.duration_s - other.duration_s)

    if bk[_BLOCKED] != ok[_BLOCKED]:
        named_time = _time_clause(best.duration_s - other.duration_s, subject=best.name)
        return f"{best.name} avoids the No Travel conditions that block {other.name}; {named_time}."

    # The winner is slower and wins only on High miles or average risk: the strict order lets a
    # short risky stretch outweigh hours of driving, so say exactly what it avoids.
    slower = bk[_DURATION] > ok[_DURATION]

    for index, label in _LEVEL_KEYS:
        if bk[index] != ok[index]:
            if slower and index == _HIGH:
                return _tradeoff(best, other, RiskLevel.HIGH)
            b, o = _fmt_pair(bk[index], ok[index])
            return f"{best.name} has {b} {label} vs {o} on {other.name}; {time}."

    avg_differs = avg_risk_differs(best, other)
    if avg_differs and slower:
        for level in (RiskLevel.HIGH, RiskLevel.MODERATE):
            if round(other.risk.miles(level), 1) > round(best.risk.miles(level), 1):
                return _tradeoff(best, other, level)

    if avg_differs:
        b_avg, o_avg = best.risk.avg_risk, other.risk.avg_risk
        o_text = "unknown" if o_avg is None else f"{o_avg:.2f}"
        return (
            f"{best.name} and {other.name} have the same No Travel, Severe and High miles; "
            f"{best.name} has lower average risk ({b_avg:.2f} vs {o_text}); {time}."
        )

    if slower:
        # Only reachable through a cycle of near-equal averages (see ``recommend``).
        extra = format_duration(best.duration_s - other.duration_s)
        return (
            f"{best.name} and {other.name} have a similar average risk and {other.name} is "
            f"{extra} faster; {best.name} is preferred because it has the lowest average risk "
            "of the closely matched routes."
        )

    # Averages within the tolerance, so time decided. High and worse miles are equal by now,
    # but Moderate miles may not be: name them rather than calling the risk the same.
    b_mod = round(best.risk.miles(RiskLevel.MODERATE), 1)
    o_mod = round(other.risk.miles(RiskLevel.MODERATE), 1)
    if o_mod < b_mod:
        return _small_risk_tradeoff(best, other)
    if o_mod > b_mod:
        b, o = _fmt_pair(b_mod, o_mod)
        return f"{best.name} has {b} Moderate miles vs {o} on {other.name}; {time}."

    if bk[_DURATION] != ok[_DURATION]:
        saved = format_duration(other.duration_s - best.duration_s)
        return (
            f"{best.name} and {other.name} have the same weather risk; "
            f"{best.name} is {saved} faster."
        )

    return (
        f"{best.name} and {other.name} are equal on weather risk and travel time; "
        f"{best.name} is listed first."
    )


def _small_risk_tradeoff(best: RouteOption, other: RouteOption) -> str:
    """``other`` has fewer Moderate miles, but its average risk is within the tolerance."""
    level = RiskLevel.MODERATE
    b_miles, o_miles = best.risk.miles(level), other.risk.miles(level)
    factors = _driver_phrase(best.risk.dominant_drivers(level))
    why = f" ({factors})" if factors else ""
    if round(o_miles, 1) == 0:
        fewer = f"avoids {_fmt_one(b_miles)} {level.label} miles{why}"
    else:
        o, b = _fmt_pair(o_miles, b_miles)
        fewer = f"has {o} {level.label} miles vs {b} on {best.name}{why}"
    if round(best.duration_s) == round(other.duration_s):
        verdict = f" and travel time is the same; {best.name} is listed first"
    else:
        slower = format_duration(other.duration_s - best.duration_s)
        verdict = f", so the faster {best.name} is recommended; {other.name} is {slower} slower"
    return f"{other.name} {fewer}, but the overall risk difference is small{verdict}."


def _tradeoff(best: RouteOption, other: RouteOption, level: RiskLevel) -> str:
    """E.g. "Route C avoids 50 Moderate miles of rain on Route A; Route C is 2 h slower"."""
    b_miles, o_miles = best.risk.miles(level), other.risk.miles(level)
    factors = _driver_phrase(other.risk.dominant_drivers(level))
    slower = _time_clause(best.duration_s - other.duration_s, subject=best.name)
    if round(b_miles, 1) == 0:
        of = f" of {factors}" if factors else ""
        return (
            f"{best.name} avoids {_fmt_one(o_miles)} {level.label} miles{of} on {other.name}; "
            f"{slower}."
        )
    b, o = _fmt_pair(b_miles, o_miles)
    why = f" ({factors})" if factors else ""
    return f"{best.name} has {b} {level.label} miles vs {o} on {other.name}{why}; {slower}."


def _driver_phrase(drivers: Sequence[Driver]) -> str:
    # A load rule only ever lifts wind, so "wind" alongside "load" reads as one factor.
    names = [d.value for d in drivers if not (d is Driver.WIND and Driver.LOAD in drivers)]
    names = ["wind at this load" if n == Driver.LOAD.value else n for n in names]
    return " and ".join(names)


def fastest(options: Sequence[RouteOption]) -> RouteOption:
    """Shortest truck travel time; route id breaks ties (same rounding as the ranking)."""
    if not options:
        raise ValueError("need at least one route")
    return min(options, key=lambda o: (round(o.duration_s), o.route_id))


def _time_clause(diff_s: float, subject: str = "it") -> str:
    text = format_duration(abs(diff_s))
    if text == "0 min":
        return "travel time is the same"
    return f"{subject} is {text} slower" if diff_s > 0 else f"{subject} is also {text} faster"


def format_duration(seconds: float) -> str:
    minutes = round(abs(seconds) / 60)
    hours, mins = divmod(minutes, 60)
    if hours == 0:
        return f"{mins} min"
    return f"{hours} h" if mins == 0 else f"{hours} h {mins} min"


def _fmt_one(miles: float) -> str:
    return f"{miles:.0f}" if miles >= 10 or miles == 0 else f"{miles:.1f}"


def _fmt_pair(a: float, b: float) -> tuple[str, str]:
    """Whole miles, unless both round to the same whole number; then one decimal."""
    decimals = 1 if round(a) == round(b) else 0
    return _fmt_miles(a, decimals), _fmt_miles(b, decimals)


def _fmt_miles(miles: float, decimals: int) -> str:
    return "0" if miles == 0 else f"{miles:.{decimals}f}"
