"""Map every failure to a JSON body ``{"error": "...", "details"?: {...}}``.

External failures never produce a partial plan or heatmap: the whole request fails with a
status the frontend can explain (400 fix your input, 503 try again shortly, 502/504 upstream).
"""

from __future__ import annotations

import logging
from typing import Any

from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import exception_handler

from routing.clients.base import (
    ExternalAPIError,
    GeocodingNotFoundError,
    InvalidResponseError,
    NoRouteError,
    RateLimitedError,
    UpstreamError,
    UpstreamTimeoutError,
    WeatherServiceBusyError,
)
from routing.clients.fixtures import MissingFixtureError
from routing.services.trip_planner import TripInputError

logger = logging.getLogger(__name__)

_SERVICE_NAMES = {
    "nominatim": "geocoding",
    "photon": "place search",
    "osrm": "routing",
    "mapbox": "routing",
    "open-meteo": "weather",
}


def _error(message: str, code: int, details: Any = None) -> Response:
    body: dict[str, Any] = {"error": message}
    if details is not None:
        body["details"] = details
    return Response(body, status=code)


def _first_message(detail: Any) -> str:
    """A readable one-liner from DRF's nested validation details."""
    if isinstance(detail, dict):
        for key, value in detail.items():
            text = _first_message(value)
            return text if key == "non_field_errors" else f"{key}: {text}"
    if isinstance(detail, list) and detail:
        return _first_message(detail[0])
    return str(detail)


def handle_exception(exc: Exception, context: dict[str, Any]) -> Response | None:
    if isinstance(exc, ValidationError):
        return _error(_first_message(exc.detail), status.HTTP_400_BAD_REQUEST, exc.detail)
    if isinstance(exc, TripInputError):
        details = {exc.field: [str(exc)]} if exc.field else None
        return _error(str(exc), status.HTTP_400_BAD_REQUEST, details)
    if isinstance(exc, GeocodingNotFoundError):
        return _error(
            f'Could not find "{exc.query}". Try a city and state, e.g. "Springfield, IL".',
            status.HTTP_400_BAD_REQUEST,
        )
    if isinstance(exc, NoRouteError):
        return _error("No driving route was found between these places.", 400)
    if isinstance(exc, ExternalAPIError):
        return _external_error(exc)
    if isinstance(exc, MissingFixtureError):
        logger.warning("offline mode: %s", exc)
        return _error(
            "Offline mode has no recorded data for this request. "
            "Set WAYFRONT_LIVE_APIS=1 to use the live services.",
            status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    response = exception_handler(exc, context)
    if response is not None:
        detail = response.data.get("detail", response.data) if response.data else ""
        response.data = {"error": str(detail)}
        return response

    logger.exception("unhandled error", exc_info=exc)
    return _error("Something went wrong on our side. Please try again.", 500)


def _external_error(exc: ExternalAPIError) -> Response:
    what = _SERVICE_NAMES.get(exc.service, exc.service)
    logger.warning("external service failed: %s", exc)
    if isinstance(exc, WeatherServiceBusyError):
        return _error("Weather service busy, try again shortly.", 503)
    if isinstance(exc, RateLimitedError):
        return _error(f"The {what} service is busy, try again shortly.", 503)
    if isinstance(exc, UpstreamTimeoutError):
        return _error(f"The {what} service did not answer in time. Please try again.", 504)
    if isinstance(exc, UpstreamError | InvalidResponseError):
        return _error(f"The {what} service is not working right now. Please try again.", 502)
    return _error(f"The {what} service failed: {exc.message}", 502)
