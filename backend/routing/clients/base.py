"""Shared plumbing for external API clients: typed errors, rate limiting, retries."""

from __future__ import annotations

import contextvars
import logging
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from concurrent.futures import Executor, Future
from contextlib import contextmanager
from typing import NamedTuple

import httpx

logger = logging.getLogger(__name__)

DEFAULT_USER_AGENT = "Wayfront/1.0 (+https://github.com/toth2000/wayfront)"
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


# --- Per-request call counting -------------------------------------------------------------


class CallStats:
    """External HTTP requests (every attempt, retries included) and weather cache use."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.calls: Counter[str] = Counter()
        self.weather_cache_hits = 0
        self.weather_cache_misses = 0

    def add_call(self, service: str) -> None:
        with self._lock:
            self.calls[service] += 1

    def add_weather_cache(self, hits: int, misses: int) -> None:
        with self._lock:
            self.weather_cache_hits += hits
            self.weather_cache_misses += misses

    def as_dict(self, services: tuple[str, ...] = ()) -> dict[str, int]:
        """Counts keyed ``nominatim``/``osrm``/``open_meteo``...; ``services`` are always listed."""
        with self._lock:
            names = dict.fromkeys((*services, *sorted(self.calls)))
            out = {name.replace("-", "_"): self.calls.get(name, 0) for name in names}
            out["weather_cache_hits"] = self.weather_cache_hits
            out["weather_cache_misses"] = self.weather_cache_misses
        return out


_current_stats: contextvars.ContextVar[CallStats | None] = contextvars.ContextVar(
    "wayfront_call_stats", default=None
)


@contextmanager
def track_calls() -> Iterator[CallStats]:
    """Count external calls made inside the block (including threads started via submit)."""
    stats = CallStats()
    token = _current_stats.set(stats)
    try:
        yield stats
    finally:
        _current_stats.reset(token)


def current_stats() -> CallStats | None:
    return _current_stats.get()


# Absolute deadline on the monotonic clock for every external call in the current request.
_deadline: contextvars.ContextVar[float | None] = contextvars.ContextVar(
    "wayfront_deadline", default=None
)


@contextmanager
def time_budget(seconds: float, *, clock: Callable[[], float] = time.monotonic) -> Iterator[None]:
    """Cap the time all external calls inside the block may take, retries included.

    Per-client timeouts and retries add up to more than the API gateway allows; without a
    shared budget the function is killed mid-request and the browser gets a gateway error
    with no CORS headers instead of a readable 504.
    """
    token = _deadline.set(clock() + seconds)
    try:
        yield
    finally:
        _deadline.reset(token)


def submit[**P, T](
    pool: Executor, fn: Callable[P, T], *args: P.args, **kwargs: P.kwargs
) -> Future[T]:
    """``pool.submit`` that carries the caller's context, so worker calls are still counted."""
    ctx = contextvars.copy_context()
    return pool.submit(ctx.run, fn, *args, **kwargs)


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
    clock: Callable[[], float] = time.monotonic,
) -> httpx.Response:
    """Send ``request``, retrying timeouts, network errors and 5xx with exponential backoff.

    429 raises :class:`RateLimitedError` at once: quota limits do not clear in a second, and
    hammering a free service is what gets an app blocked. Any other response (2xx or 4xx) is
    returned so the caller can read the service's own error format.

    Inside :func:`time_budget`, each attempt's timeout is cut to the time left, and no attempt
    or retry starts once the budget is spent.
    """
    deadline = _deadline.get()
    error: UpstreamError | None = None
    for attempt in range(retries + 1):
        if limiter is not None:
            limiter.acquire()
        if deadline is not None:
            remaining = deadline - clock()
            if remaining <= 0:
                raise error or UpstreamTimeoutError(service, "request time budget used up")
            configured = client.timeout.read
            request.extensions["timeout"] = httpx.Timeout(
                remaining if configured is None else min(configured, remaining)
            ).as_dict()
        stats = _current_stats.get()
        if stats is not None:
            stats.add_call(service)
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
            if deadline is not None and clock() + delay >= deadline:
                break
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
