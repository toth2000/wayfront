import httpx
import pytest


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """The test suite never calls the network: real transports fail loudly."""

    def blocked(self: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        raise RuntimeError(f"network access in tests is forbidden: {request.url}")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", blocked)
