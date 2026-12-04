"""Recorded HTTP fixtures: replay them in tests and local dev, record them once from live APIs.

A fixture file holds one request/response pair. Requests match on method, host, path and the
sorted query string (secrets such as ``access_token`` are stripped before matching or saving).
"""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import parse_qsl, urlencode

import httpx

_SECRET_PARAMS = frozenset({"access_token", "key", "apikey"})

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "tests" / "fixtures"


class MissingFixtureError(RuntimeError):
    """A request has no recorded fixture. Not an ExternalAPIError: it is a setup problem."""


def _public_url(url: httpx.URL) -> str:
    params = sorted((k, v) for k, v in parse_qsl(url.query.decode()) if k not in _SECRET_PARAMS)
    query = f"?{urlencode(params)}" if params else ""
    return f"{url.scheme}://{url.host}{url.path}{query}"


def fixture_key(method: str, url: httpx.URL | str) -> str:
    return f"{method.upper()} {_public_url(httpx.URL(url))}"


class FixtureTransport(httpx.BaseTransport):
    """Serves recorded responses; never touches the network."""

    def __init__(self, directory: Path = FIXTURES_DIR) -> None:
        self._responses: dict[str, dict[str, object]] = {}
        for path in sorted(directory.rglob("*.json")):
            data = json.loads(path.read_text())
            if not isinstance(data, dict) or "request" not in data:
                continue  # not an HTTP fixture (e.g. trip metadata)
            req = data["request"]
            self._responses[fixture_key(req["method"], req["url"])] = data
        self.requests: list[httpx.Request] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        key = fixture_key(request.method, request.url)
        data = self._responses.get(key)
        if data is None:
            raise MissingFixtureError(
                f"no recorded fixture for {key}. Record one with "
                "WAYFRONT_LIVE_APIS=1 python scripts/record_fixtures.py"
            )
        body = data["body"]
        content = json.dumps(body).encode() if not isinstance(body, str) else body.encode()
        return httpx.Response(
            status_code=int(data["status"]),  # type: ignore[arg-type]
            headers={"content-type": str(data.get("content_type", "application/json"))},
            content=content,
            request=request,
        )


class RecordingTransport(httpx.BaseTransport):
    """Forwards to a real transport and saves each exchange as ``<prefix>_<n>.json``."""

    def __init__(self, directory: Path, inner: httpx.BaseTransport | None = None) -> None:
        self.directory = directory
        self.inner = inner or httpx.HTTPTransport()
        self.prefix = "call"
        self._counts: dict[str, int] = {}
        self.saved: list[Path] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        response = self.inner.handle_request(request)
        response.read()
        content_type = response.headers.get("content-type", "application/json")
        try:
            body: object = json.loads(response.content)
        except ValueError:
            body = response.text
        n = self._counts.get(self.prefix, 0) + 1
        self._counts[self.prefix] = n
        path = self.directory / f"{self.prefix}_{n:02d}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "request": {"method": request.method, "url": _public_url(request.url)},
            "status": response.status_code,
            "content_type": content_type.split(";")[0],
            "body": body,
        }
        path.write_text(json.dumps(record, separators=(",", ":")) + "\n")
        self.saved.append(path)
        return httpx.Response(
            status_code=response.status_code,
            headers={"content-type": content_type},
            content=response.content,
            request=request,
        )
