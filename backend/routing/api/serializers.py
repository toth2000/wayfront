"""Request validation and response shapes for the plan and heatmap endpoints."""

from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Any

from rest_framework import serializers

from routing.clients.geocoding_api import normalize_query
from routing.clients.places_api import MAX_LIMIT, MAX_QUERY_CHARS, MIN_QUERY_CHARS, PlaceSuggestion
from routing.domain.checkpoints import METERS_PER_MILE
from routing.domain.models import RiskLevel, ScoredCheckpoint
from routing.services.geometry import CONTINENTAL_US, BBox, in_bbox
from routing.services.heatmap import Heatmap, validate_bbox
from routing.services.trip_planner import (
    PAST_GRACE,
    PickedPlace,
    PlannedRoute,
    RiskSegment,
    TripPlan,
    TripRequest,
    departure_window_error,
)

INTERVALS = (10, 25, 50)
# The heatmap starts at the plan's departure, which may have been "now" when the plan was
# made; a retry after a busy weather service must not fail just because minutes have passed.
HEATMAP_PAST_GRACE = timedelta(hours=3)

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


def check_window(
    when: datetime, now: datetime, what: str, past_grace: timedelta = PAST_GRACE
) -> None:
    error = departure_window_error(when, now, what, past_grace)
    if error:
        raise serializers.ValidationError(error)


def parse_local_datetime(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise serializers.ValidationError(
            "departure_local must be a local date-time, e.g. 2026-12-04T14:00."
        ) from exc
    if parsed.tzinfo is not None:
        raise serializers.ValidationError(
            "departure_local is a wall-clock time at the origin; send it without a UTC offset, "
            "or use departure_iso."
        )
    return parsed


class _LoadField(serializers.FloatField):
    def to_internal_value(self, data: Any) -> float:
        value = super().to_internal_value(data)
        if not math.isfinite(value) or value <= 0:
            raise serializers.ValidationError("Load must be a positive number of pounds.")
        return value


class _PlaceField(serializers.Field):  # type: ignore[type-arg]
    """Free text to geocode, or ``{label, lat, lon}`` from a picked suggestion."""

    _text = serializers.CharField(max_length=200)

    def to_internal_value(self, data: Any) -> str | PickedPlace:
        if isinstance(data, str):
            return str(self._text.run_validation(data))
        if not isinstance(data, dict):
            raise serializers.ValidationError(
                "Give a place name, or {label, lat, lon} from a suggestion."
            )
        label = self._text.run_validation(data.get("label", ""))
        try:
            lat, lon = float(data["lat"]), float(data["lon"])
        except (KeyError, TypeError, ValueError) as exc:
            raise serializers.ValidationError("A picked place needs numeric lat and lon.") from exc
        # Coordinates skip the geocoder's US filter, so the same limit is enforced here.
        if not (math.isfinite(lat) and math.isfinite(lon) and in_bbox(lat, lon, CONTINENTAL_US)):
            raise serializers.ValidationError(f"{label} is outside the contiguous United States.")
        return PickedPlace(str(label), lat, lon)

    def to_representation(self, value: Any) -> Any:
        return value


def _place_text(place: str | PickedPlace) -> str:
    return normalize_query(place.label if isinstance(place, PickedPlace) else place)


class PlanRequestSerializer(serializers.Serializer[TripRequest]):
    origin = _PlaceField()
    destination = _PlaceField()
    departure_iso = serializers.CharField(required=False)
    departure_local = serializers.CharField(required=False)
    load_lbs = _LoadField()
    interval_miles = serializers.ChoiceField(
        choices=INTERVALS, error_messages={"invalid_choice": "Interval must be 10, 25 or 50 miles."}
    )

    def validate_departure_iso(self, value: str) -> datetime:
        departure = parse_aware_datetime(value, "departure_iso")
        check_window(departure, self.context["now"], "Departure")
        return departure

    def validate_departure_local(self, value: str) -> datetime:
        # The window is checked by the planner once the origin's time zone is known.
        return parse_local_datetime(value)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        given = [f for f in ("departure_iso", "departure_local") if f in attrs]
        if len(given) != 1:
            raise serializers.ValidationError(
                {"departure_local": "Give the departure as departure_local or departure_iso."}
            )
        # Picked places that are different but close together are caught by the planner's
        # distance check after geocoding.
        if _place_text(attrs["origin"]) == _place_text(attrs["destination"]):
            raise serializers.ValidationError(
                {"destination": "Destination must be different from the origin."}
            )
        return attrs

    def to_request(self) -> TripRequest:
        data = self.validated_data
        return TripRequest(
            origin=data["origin"],
            destination=data["destination"],
            departure=data.get("departure_iso"),
            departure_local=data.get("departure_local"),
            load_lbs=data["load_lbs"],
            interval_miles=int(data["interval_miles"]),
        )


class PlacesQuerySerializer(serializers.Serializer[dict[str, Any]]):
    q = serializers.CharField(max_length=MAX_QUERY_CHARS)
    limit = serializers.IntegerField(min_value=1, max_value=MAX_LIMIT, default=6)

    def validate_q(self, value: str) -> str:
        query = " ".join(value.split())
        if len(query) < MIN_QUERY_CHARS:
            raise serializers.ValidationError(
                f"Type at least {MIN_QUERY_CHARS} characters to search."
            )
        return query


def places_json(places: list[PlaceSuggestion]) -> list[dict[str, Any]]:
    return [
        {"label": p.label, "name": p.name, "state": p.state, "lat": p.lat, "lon": p.lon}
        for p in places
    ]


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
        check_window(start, self.context["now"], "Heatmap start", HEATMAP_PAST_GRACE)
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


def _segment_json(s: RiskSegment) -> dict[str, Any]:
    return {
        "start_index": s.start_index,
        "end_index": s.end_index,
        "level": None if s.level is None else LEVEL_KEYS[s.level],
    }


def _route_json(r: PlannedRoute) -> dict[str, Any]:
    risk = r.risk
    return {
        "id": r.id,
        "name": r.name,
        "synthetic": r.route.synthetic,
        "geometry": {"type": "LineString", "coordinates": [list(c) for c in r.display_coords]},
        "risk_segments": [_segment_json(s) for s in r.risk_segments],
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
        "departure_iso": plan.departure.isoformat(),
        "origin_timezone": plan.origin_timezone,
        "load_lbs": plan.request.load_lbs,
        "interval_miles": plan.request.interval_miles,
    }


def heatmap_json(heatmap: Heatmap) -> dict[str, Any]:
    return {
        "grid": [[p.lat, p.lon] for p in heatmap.grid],
        "hours": [h.isoformat() for h in heatmap.hours],
        "frames": heatmap.frames,
    }
