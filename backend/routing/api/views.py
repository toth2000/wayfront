from __future__ import annotations

import logging
import time

from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from routing.api.serializers import (
    HeatmapRequestSerializer,
    PlacesQuerySerializer,
    PlanRequestSerializer,
    heatmap_json,
    places_json,
    plan_json,
)
from routing.clients.base import time_budget, track_calls
from routing.services import providers
from routing.services.heatmap import build_heatmap
from routing.services.trip_planner import TripPlanner

logger = logging.getLogger(__name__)

# The API gateway gives up at ~30 s and Lambda at 29 s; the rest covers cold start and
# building the response, so a slow upstream ends as a readable 504 rather than a gateway error.
REQUEST_BUDGET_S = 24.0


def server_timing(timings_ms: dict[str, float], counts: dict[str, int]) -> str:
    """Stage durations, then counts as ``calls_<service>;desc=N`` / ``weather_cache_*;desc=N``."""
    parts = [f"{name};dur={ms:.1f}" for name, ms in timings_ms.items()]
    for name, n in counts.items():
        metric = name if name.startswith("weather_cache") else f"calls_{name}"
        parts.append(f"{metric};desc={n}")
    return ", ".join(parts)


class PlanView(APIView):
    def post(self, request: Request) -> Response:
        serializer = PlanRequestSerializer(data=request.data, context={"now": providers.now()})
        serializer.is_valid(raise_exception=True)
        planner = TripPlanner(
            providers.geocoder(),
            providers.route_finder(),
            providers.weather(),
            duration_factor=providers.duration_factor(),
            routing_service=providers.route_finder().provider.name,
            now=providers.now,
        )
        with time_budget(REQUEST_BUDGET_S):
            plan = planner.plan(serializer.to_request())
        response = Response(plan_json(plan))
        response["Server-Timing"] = server_timing(plan.timings_ms, plan.external_calls)
        return response


class PlacesView(APIView):
    def get(self, request: Request) -> Response:
        serializer = PlacesQuerySerializer(data=request.query_params)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        started = time.perf_counter()
        with track_calls() as stats:
            places = providers.places().suggest(data["q"], data["limit"])
        total_ms = (time.perf_counter() - started) * 1000
        counts = stats.as_dict(("photon",))
        del counts["weather_cache_hits"], counts["weather_cache_misses"]
        response = Response(places_json(places))
        response["Server-Timing"] = server_timing({"total": total_ms}, counts)
        return response


class HeatmapView(APIView):
    def post(self, request: Request) -> Response:
        serializer = HeatmapRequestSerializer(data=request.data, context={"now": providers.now()})
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        started = time.perf_counter()
        with track_calls() as stats, time_budget(REQUEST_BUDGET_S):
            heatmap = build_heatmap(
                providers.weather(), data["bbox"], data["start_hour_utc"], data["load_lbs"]
            )
        total_ms = (time.perf_counter() - started) * 1000
        counts = stats.as_dict(("open-meteo",))
        logger.info(
            "heatmap %d points x %d hours in %.0fms; calls %s",
            len(heatmap.grid),
            len(heatmap.hours),
            total_ms,
            " ".join(f"{k}={v}" for k, v in counts.items()),
        )
        response = Response(heatmap_json(heatmap))
        response["Server-Timing"] = server_timing({"total": total_ms}, counts)
        return response
