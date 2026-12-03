"""Shared plumbing for external API clients: typed errors, rate limiting, retries."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import NamedTuple

import httpx

logger = logging.getLogger(__name__)

DEFAULT_USER_AGENT = "Haulcast/1.0 (+https://github.com/toth2000/haulcast)"
DEFAULT_RETRIES = 2
DEFAULT_BACKOFF_S = 0.5


class LatLon(NamedTuple):
    lat: float
    lon: float


# --- Errors -------------------------------------------------------------------------------


class ExternalAPIError(Exception):
    """Base for every failure talking to an external service."""

    def __init__(self, service: str, message: str) -> None:
        super().__init__(f"{service}: {message}")
        self.service = service
        self.message = message


class UpstreamError(ExternalAPIError):
    """The service could not be reached or kept failing (network error, 5xx) after retries."""


class UpstreamTimeoutError(UpstreamError):
    """The service did not answer in time after retries."""


class RateLimitedError(ExternalAPIError):
    """The service refused the request because of a rate or quota limit (not retried)."""


class WeatherServiceBusyError(RateLimitedError):
    """Open-Meteo rate/quota limit hit. The API maps this to HTTP 503."""

    def __init__(self, service: str = "open-meteo", message: str = "") -> None:
        super().__init__(service, message or "weather service busy, try again shortly")


class InvalidResponseError(ExternalAPIError):
    """The service answered with something we do not understand (bad shape, changed units)."""


class NotFoundError(ExternalAPIError):
    """The service answered correctly but found nothing."""


class NoRouteError(NotFoundError):
    """The routing service found no route between the points."""


class GeocodingNotFoundError(NotFoundError):
    """The geocoder found no place for the query."""

    def __init__(self, service: str, query: str) -> None:
        super().__init__(service, f"no place found for {query!r}")
        self.query = query


# --- Rate limiting ------------------------------------------------------------------------


class RateLimiter:
    """Minimum spacing between calls (thread-safe; callers queue in order).

    Per-process only: the budget lives in this process's memory. On AWS Lambda every warm
    container is a separate process with its own 1 req/s budget, so N concurrent containers
    can send up to N req/s in total. Fine at demo traffic; a shared limiter (e.g. Redis) or
    capped Lambda concurrency would be needed to enforce the limit across containers.
    """

    def __init__(
        self,
        min_interval_s: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.min_interval_s = min_interval_s
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._next_allowed = float("-inf")

    def acquire(self) -> None:
        with self._lock:
            now = self._clock()
            wait = self._next_allowed - now
            if wait > 0:
                self._sleep(wait)
                now += wait
            self._next_allowed = now + self.min_interval_s


# --- HTTP with retries --------------------------------------------------------------------


def send_with_retries(
    client: httpx.Client,
    request: httpx.Request,
    *,
    service: str,
    retries: int = DEFAULT_RETRIES,
    backoff_s: float = DEFAULT_BACKOFF_S,
    limiter: RateLimiter | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> httpx.Response:
    """Send ``request``, retrying timeouts, network errors and 5xx with exponential backoff.

    429 raises :class:`RateLimitedError` at once: quota limits do not clear in a second, and
    hammering a free service is what gets an app blocked. Any other response (2xx or 4xx) is
    returned so the caller can read the service's own error format.
    """
    error: UpstreamError | None = None
    for attempt in range(retries + 1):
        if limiter is not None:
            limiter.acquire()
        try:
            response = client.send(request)
        except httpx.TimeoutException as exc:
            error = UpstreamTimeoutError(service, f"timed out ({type(exc).__name__})")
        except httpx.TransportError as exc:
            error = UpstreamError(service, f"network error ({type(exc).__name__})")
        else:
            if response.status_code == 429:
                raise RateLimitedError(service, "rate limit exceeded (HTTP 429)")
            if response.status_code < 500:
                return response
            error = UpstreamError(service, f"HTTP {response.status_code}")

        if attempt < retries:
            delay = backoff_s * (2**attempt)
            logger.warning(
                "%s attempt %d failed (%s); retrying in %.1fs",
                service,
                attempt + 1,
                error.message,
                delay,
            )
            sleep(delay)

    assert error is not None
    raise error


def json_body(response: httpx.Response, service: str) -> object:
    try:
        return response.json()
    except ValueError as exc:
        raise InvalidResponseError(service, "response is not JSON") from exc
