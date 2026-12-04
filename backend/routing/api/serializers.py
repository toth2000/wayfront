"""Request validation and response shapes for the plan and heatmap endpoints."""

from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Any

from rest_framework import serializers

from routing.clients.geocoding_api import normalize_query
from routing.domain.checkpoints import METERS_PER_MILE
from routing.domain.models import RiskLevel, ScoredCheckpoint
from routing.services.geometry import BBox
from routing.services.heatmap import Heatmap, validate_bbox
from routing.services.trip_planner import PlannedRoute, TripPlan, TripRequest

INTERVALS = (10, 25, 50)
# A departure a few minutes "in the past" is usually clock skew or time spent filling the form.
PAST_GRACE = timedelta(minutes=5)
MAX_AHEAD = timedelta(days=7)

LEVEL_KEYS = {
    RiskLevel.LOW: "low",
    RiskLevel.MODERATE: "moderate",
    RiskLevel.HIGH: "high",
    RiskLevel.SEVERE: "severe",
    RiskLevel.NO_TRAVEL: "no_travel",
}


def parse_aware_datetime(value: str, field: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise serializers.ValidationError(
            f"{field} must be an ISO 8601 date-time, e.g. 2026-12-04T14:00:00-07:00."
        ) from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise serializers.ValidationError(
            f"{field} needs a UTC offset (e.g. -07:00 or Z) so the time is unambiguous."
        )
    return parsed


def check_window(when: datetime, now: datetime, what: str) -> None:
    if when < now - PAST_GRACE:
        raise serializers.ValidationError(f"{what} is in the past.")
    if when > now + MAX_AHEAD:
        raise serializers.ValidationError(f"{what} must be within 7 days from now.")


class _LoadField(serializers.FloatField):
    def to_internal_value(self, data: Any) -> float:
        value = super().to_internal_value(data)
        if not math.isfinite(value) or value <= 0:
            raise serializers.ValidationError("Load must be a positive number of pounds.")
        return value


class PlanRequestSerializer(serializers.Serializer[TripRequest]):
    origin = serializers.CharField(max_length=200)
    destination = serializers.CharField(max_length=200)
    departure_iso = serializers.CharField()
    load_lbs = _LoadField()
    interval_miles = serializers.ChoiceField(
        choices=INTERVALS, error_messages={"invalid_choice": "Interval must be 10, 25 or 50 miles."}
    )

    def validate_departure_iso(self, value: str) -> datetime:
        departure = parse_aware_datetime(value, "departure_iso")
        check_window(departure, self.context["now"], "Departure")
        return departure

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if normalize_query(attrs["origin"]) == normalize_query(attrs["destination"]):
            raise serializers.ValidationError(
                {"destination": "Destination must be different from the origin."}
            )
        return attrs

    def to_request(self) -> TripRequest:
        data = self.validated_data
        return TripRequest(
            origin=data["origin"],
            destination=data["destination"],
            departure=data["departure_iso"],
            load_lbs=data["load_lbs"],
            interval_miles=int(data["interval_miles"]),
        )


class HeatmapRequestSerializer(serializers.Serializer[dict[str, Any]]):
    bbox = serializers.ListField(
        child=serializers.FloatField(), min_length=4, max_length=4, help_text="[w, s, e, n]"
    )
    start_hour_utc = serializers.CharField()
    load_lbs = _LoadField()

    def validate_bbox(self, value: list[float]) -> BBox:
        box = BBox(*value)
        try:
            validate_bbox(box)
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from exc
        return box

    def validate_start_hour_utc(self, value: str) -> datetime:
        start = parse_aware_datetime(value, "start_hour_utc")
        check_window(start, self.context["now"], "Heatmap start")
        return start


# --- Responses ----------------------------------------------------------------------------


def _iso(t: datetime | None) -> str | None:
    return None if t is None else t.replace(microsecond=0).isoformat()


def _checkpoint_json(c: ScoredCheckpoint) -> dict[str, Any]:
    w = c.weather
    a = c.assessment
    return {
        "lat": round(c.checkpoint.lat, 5),
        "lon": round(c.checkpoint.lon, 5),
        "mile": round(c.checkpoint.mile, 1),
        "eta": _iso(c.checkpoint.eta),
        "forecast_hour": _iso(w.forecast_hour) if w else None,
        "wind_mph": round(w.wind_mph, 1) if w else None,
        "gust_mph": round(w.gust_mph, 1) if w and w.gust_mph is not None else None,
        "rain_in_hr": round(w.rain_in_hr, 4) if w else None,
        "snow_in_hr": round(w.snow_in_hr, 4) if w else None,
        "level": LEVEL_KEYS[a.level] if a else None,
        "score": int(a.level) if a else None,
        "drivers": [str(d) for d in a.drivers] if a else [],
    }


def _route_json(r: PlannedRoute) -> dict[str, Any]:
    risk = r.risk
    return {
        "id": r.id,
        "name": r.name,
        "synthetic": r.route.synthetic,
        "geometry": {"type": "LineString", "coordinates": [list(c) for c in r.display_coords]},
        "distance_mi": round(r.route.distance_m / METERS_PER_MILE, 1),
        "duration_s": round(r.duration_s),
        "eta_arrival": _iso(r.eta_arrival),
        "miles_per_level": {key: round(risk.miles(level), 2) for level, key in LEVEL_KEYS.items()},
        "unknown_miles": round(risk.unknown_miles, 2),
        "unknown_checkpoints": risk.unknown_checkpoints,
        "avg_risk": None if risk.avg_risk is None else round(risk.avg_risk, 3),
        "blocked": risk.blocked,
        "checkpoints": [_checkpoint_json(c) for c in r.checkpoints],
    }


def plan_json(plan: TripPlan) -> dict[str, Any]:
    def place(p: Any) -> dict[str, Any]:
        return {"query": p.query, "name": p.name, "lat": p.lat, "lon": p.lon}

    return {
        "routes": [_route_json(r) for r in plan.routes],
        "recommended_route_id": plan.recommended_route_id,
        "fastest_route_id": plan.fastest_route_id,
        "reasons": plan.reasons,
        "warnings": plan.warnings,
        "corridor_bbox": plan.corridor_bbox.as_list(),
        "origin": place(plan.origin),
        "destination": place(plan.destination),
        "departure_iso": plan.request.departure.isoformat(),
        "load_lbs": plan.request.load_lbs,
        "interval_miles": plan.request.interval_miles,
    }


def heatmap_json(heatmap: Heatmap) -> dict[str, Any]:
    return {
        "grid": [[p.lat, p.lon] for p in heatmap.grid],
        "hours": [h.isoformat() for h in heatmap.hours],
        "frames": heatmap.frames,
    }
