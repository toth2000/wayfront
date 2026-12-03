"""Shared test data: the recorded Denver -> Chicago trip and small fakes."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime
from typing import Any

import httpx

from routing.clients.base import LatLon
from routing.clients.fixtures import FIXTURES_DIR

TRIP: dict[str, Any] = json.loads((FIXTURES_DIR / "trips" / "denver_chicago.json").read_text())
ORIGIN = LatLon(TRIP["origin"]["lat"], TRIP["origin"]["lon"])
DESTINATION = LatLon(TRIP["destination"]["lat"], TRIP["destination"]["lon"])
RECORDED_AT = datetime.fromisoformat(TRIP["recorded_at"])
DEPARTURE = datetime.fromisoformat(TRIP["departure_iso"])


def load_fixture(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES_DIR / name).read_text())
    return data


def no_sleep(_seconds: float) -> None:
    pass


class SleepRecorder:
    def __init__(self) -> None:
        self.calls: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


class CountingLimiter:
    """Stands in for RateLimiter: counts acquisitions, never sleeps."""

    def __init__(self) -> None:
        self.acquired = 0

    def acquire(self) -> None:
        self.acquired += 1


class Scripted(httpx.MockTransport):
    """A mock transport that answers with the given responses in order and keeps the requests."""

    def __init__(self, *responses: httpx.Response | Exception) -> None:
        self.requests: list[httpx.Request] = []
        queue = list(responses)

        def handler(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            item = queue.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

        super().__init__(handler)


def handler_transport(
    fn: Callable[[httpx.Request], httpx.Response],
) -> tuple[httpx.MockTransport, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return fn(request)

    return httpx.MockTransport(handler), seen
