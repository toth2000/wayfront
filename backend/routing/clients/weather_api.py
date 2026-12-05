"""Hourly forecasts from Open-Meteo, batched, deduped and cached to protect the free quota.

- Every lookup snaps to a 0.1 degree grid (~7 mi) and is deduped before any call; the cache key
  is (snapped lat, snapped lon, forecast hour UTC). Callers keep their true coordinates.
- Missing cells go out in as few requests as the URL-length limit allows, for one hour window
  (``start_hour``/``end_hour``, never ``forecast_days``, which starts at 00:00 UTC today).
- Units are asserted on every response: a silent unit change would corrupt every risk level.
- 429 or a "limit exceeded" answer raises WeatherServiceBusyError (the API returns 503).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import httpx
from cachetools import TTLCache

from routing.clients.base import (
    DEFAULT_BACKOFF_S,
    DEFAULT_RETRIES,
    DEFAULT_USER_AGENT,
    InvalidResponseError,
    LatLon,
    RateLimitedError,
    WeatherServiceBusyError,
    current_stats,
    json_body,
    send_with_retries,
    submit,
)
from routing.domain.local_time import add_elapsed
from routing.domain.models import WeatherSample

SERVICE = "open-meteo"
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"

GRID_DEG = 0.1
FORECAST_DAYS = 16  # horizon: today (UTC) plus 15 days
MAX_URL_LENGTH = 4000  # GET only; long URLs are refused by some servers and proxies

HOURLY_VARS = ("wind_speed_10m", "wind_gusts_10m", "rain", "showers", "snowfall")
EXPECTED_UNITS = {
    "wind_speed_10m": "mp/h",
    "wind_gusts_10m": "mp/h",
    "rain": "inch",
    "showers": "inch",
    "snowfall": "inch",
}
_REQUIRED_VARS = ("wind_speed_10m", "rain", "showers", "snowfall")  # gusts are informational

_CACHE_TTL_S = 30 * 60
_CACHE_SIZE = 200_000  # (cell, hour) entries; a 1,000 mi trip plus its heatmap is ~20k
_HOUR = timedelta(hours=1)

Series = dict[datetime, WeatherSample | None]


def snap(lat: float, lon: float) -> LatLon:
    """The 0.1 degree grid cell a point belongs to (round to the nearest cell centre)."""
    return LatLon(round(lat / GRID_DEG) * GRID_DEG, round(lon / GRID_DEG) * GRID_DEG)


def _cell_key(cell: LatLon) -> LatLon:
    # Normalise float noise (e.g. 39.300000000000004) so equal cells hash equal.
    return LatLon(round(cell.lat, 1), round(cell.lon, 1))


def cell_of(lat: float, lon: float) -> LatLon:
    """The key :meth:`OpenMeteoClient.hourly` uses for the cell containing (lat, lon)."""
    return _cell_key(snap(lat, lon))


def floor_hour(t: datetime) -> datetime:
    if t.tzinfo is None:
        raise ValueError("datetime must be timezone-aware")
    return t.astimezone(UTC).replace(minute=0, second=0, microsecond=0)


def nearest_hour(t: datetime) -> datetime:
    """The forecast hour nearest ``t`` (UTC). Exactly half past rounds up."""
    return floor_hour(add_elapsed(t, timedelta(minutes=30)))


class OpenMeteoClient:
    def __init__(
        self,
        *,
        base_url: str = OPEN_METEO_URL,
        user_agent: str = DEFAULT_USER_AGENT,
        transport: httpx.BaseTransport | None = None,
        timeout_s: float = 12.0,
        max_url_length: int = MAX_URL_LENGTH,
        max_workers: int = 4,
        retries: int = DEFAULT_RETRIES,
        backoff_s: float = DEFAULT_BACKOFF_S,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._base_url = base_url
        self._http = httpx.Client(
            transport=transport, timeout=timeout_s, headers={"User-Agent": user_agent}
        )
        self._max_url_length = max_url_length
        self._max_workers = max_workers
        self._retries = retries
        self._backoff_s = backoff_s
        self._sleep = sleep
        self._now = now
        self._cache: TTLCache[tuple[LatLon, datetime], WeatherSample | None] = TTLCache(
            _CACHE_SIZE, _CACHE_TTL_S
        )
        self._lock = threading.Lock()
        self.calls = 0  # HTTP requests sent (for the performance report)
        self.locations_requested = 0  # what the quota is assumed to count

    # --- Public API -----------------------------------------------------------------------

    def last_forecast_hour(self) -> datetime:
        today = self._now().astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        return today + timedelta(days=FORECAST_DAYS) - _HOUR

    def samples_at(
        self, queries: Sequence[tuple[float, float, datetime]]
    ) -> list[WeatherSample | None]:
        """For each (lat, lon, eta): the sample at the forecast hour nearest the ETA, or None if
        the forecast is unavailable (beyond the horizon, or the service returned nulls)."""
        if not queries:
            return []
        hours = [nearest_hour(eta) for _, _, eta in queries]
        series = self.hourly([LatLon(lat, lon) for lat, lon, _ in queries], min(hours), max(hours))
        return [
            series[_cell_key(snap(lat, lon))].get(hour)
            for (lat, lon, _), hour in zip(queries, hours, strict=True)
        ]

    def hourly(
        self, points: Sequence[LatLon], start: datetime, end: datetime
    ) -> dict[LatLon, Series]:
        """Hourly samples from ``floor_hour(start)`` to ``floor_hour(end)`` inclusive, keyed by
        snapped grid cell. Hours past the forecast horizon map to None."""
        start_h, end_h = floor_hour(start), floor_hour(end)
        if end_h < start_h:
            raise ValueError("end must not be before start")
        hours = [start_h + i * _HOUR for i in range((end_h - start_h) // _HOUR + 1)]
        cells = list(dict.fromkeys(_cell_key(snap(p.lat, p.lon)) for p in points))

        result: dict[LatLon, Series] = {}
        missing: list[LatLon] = []
        with self._lock:
            for cell in cells:
                if all((cell, h) in self._cache for h in hours):
                    result[cell] = {h: self._cache[(cell, h)] for h in hours}
                else:
                    missing.append(cell)

        stats = current_stats()
        if stats is not None:
            stats.add_weather_cache(hits=len(cells) - len(missing), misses=len(missing))

        if missing:
            fetch_end = min(end_h, self.last_forecast_hour())
            fetched = self._fetch(missing, start_h, fetch_end) if start_h <= fetch_end else {}
            with self._lock:
                for cell in missing:
                    got = fetched.get(cell, {})
                    series = {h: got.get(h) for h in hours}
                    for h, sample in series.items():
                        self._cache[(cell, h)] = sample
                    result[cell] = series
        return result

    # --- HTTP -----------------------------------------------------------------------------

    def _base_params(self, start: datetime, end: datetime) -> dict[str, str]:
        return {
            "hourly": ",".join(HOURLY_VARS),
            "wind_speed_unit": "mph",
            "precipitation_unit": "inch",
            "timezone": "GMT",
            "start_hour": start.strftime("%Y-%m-%dT%H:%M"),
            "end_hour": end.strftime("%Y-%m-%dT%H:%M"),
        }

    def _chunks(self, cells: list[LatLon], start: datetime, end: datetime) -> list[list[LatLon]]:
        base_len = len(
            str(
                self._http.build_request(
                    "GET", self._base_url, params=self._base_params(start, end)
                ).url
            )
        ) + len("&latitude=&longitude=")
        chunks: list[list[LatLon]] = []
        current: list[LatLon] = []
        length = base_len
        for cell in cells:
            # Each point adds its two numbers plus a URL-encoded comma ("%2C") to each list.
            extra = len(f"{cell.lat:.1f}") + len(f"{cell.lon:.1f}") + 6
            if current and length + extra > self._max_url_length:
                chunks.append(current)
                current, length = [], base_len
            current.append(cell)
            length += extra
        if current:
            chunks.append(current)
        return chunks

    def _fetch(
        self, cells: list[LatLon], start: datetime, end: datetime
    ) -> dict[LatLon, dict[datetime, WeatherSample | None]]:
        chunks = self._chunks(cells, start, end)
        if len(chunks) == 1:
            parts = [self._fetch_chunk(chunks[0], start, end)]
        else:
            with ThreadPoolExecutor(max_workers=min(self._max_workers, len(chunks))) as pool:
                futures = [submit(pool, self._fetch_chunk, c, start, end) for c in chunks]
                parts = [f.result() for f in futures]
        merged: dict[LatLon, dict[datetime, WeatherSample | None]] = {}
        for part in parts:
            merged.update(part)
        return merged

    def _fetch_chunk(
        self, cells: list[LatLon], start: datetime, end: datetime
    ) -> dict[LatLon, dict[datetime, WeatherSample | None]]:
        params = self._base_params(start, end)
        params["latitude"] = ",".join(f"{c.lat:.1f}" for c in cells)
        params["longitude"] = ",".join(f"{c.lon:.1f}" for c in cells)
        request = self._http.build_request("GET", self._base_url, params=params)
        with self._lock:
            self.calls += 1
            self.locations_requested += len(cells)
        try:
            response = send_with_retries(
                self._http,
                request,
                service=SERVICE,
                retries=self._retries,
                backoff_s=self._backoff_s,
                sleep=self._sleep,
            )
        except RateLimitedError as exc:
            raise WeatherServiceBusyError() from exc

        data = json_body(response, SERVICE)
        if response.status_code != 200:
            reason = data.get("reason", "") if isinstance(data, dict) else ""
            if "limit" in str(reason).lower():
                raise WeatherServiceBusyError()
            raise InvalidResponseError(SERVICE, f"HTTP {response.status_code}: {reason}")

        # One location answers with an object, several with a list (same order as requested).
        items = data if isinstance(data, list) else [data]
        if len(items) != len(cells):
            raise InvalidResponseError(
                SERVICE, f"asked for {len(cells)} locations, got {len(items)}"
            )
        return {cell: _parse_location(item) for cell, item in zip(cells, items, strict=True)}


def _parse_location(item: object) -> dict[datetime, WeatherSample | None]:
    if not isinstance(item, dict):
        raise InvalidResponseError(SERVICE, "location entry is not an object")
    units = item.get("hourly_units")
    hourly = item.get("hourly")
    if not isinstance(units, dict) or not isinstance(hourly, dict):
        raise InvalidResponseError(SERVICE, "missing hourly data or units")
    for var, unit in EXPECTED_UNITS.items():
        if units.get(var) != unit:
            raise InvalidResponseError(
                SERVICE, f"unit for {var} is {units.get(var)!r}, expected {unit!r}"
            )
    try:
        times = hourly["time"]
        columns = {var: hourly[var] for var in HOURLY_VARS}
        out: dict[datetime, WeatherSample | None] = {}
        for i, t in enumerate(times):
            hour = datetime.fromisoformat(t).replace(tzinfo=UTC)
            values = {var: columns[var][i] for var in HOURLY_VARS}
            if any(values[var] is None for var in _REQUIRED_VARS):
                out[hour] = None
                continue
            gust = values["wind_gusts_10m"]
            out[hour] = WeatherSample(
                forecast_hour=hour,
                wind_mph=float(values["wind_speed_10m"]),
                gust_mph=float(gust) if gust is not None else None,
                rain_in_hr=float(values["rain"]) + float(values["showers"]),
                snow_in_hr=float(values["snowfall"]),
            )
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise InvalidResponseError(SERVICE, f"malformed hourly data: {exc}") from exc
    return out
