from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from routing.clients.base import (
    RateLimitedError,
    RateLimiter,
    UpstreamError,
    UpstreamTimeoutError,
    send_with_retries,
    submit,
    time_budget,
    track_calls,
)
from routing.clients.fixtures import (
    FixtureTransport,
    MissingFixtureError,
    RecordingTransport,
    fixture_key,
)
from routing.tests.clients.helpers import CountingLimiter, Scripted, SleepRecorder, no_sleep

URL = "https://example.test/api"


def send(transport: httpx.BaseTransport, **kwargs: object) -> httpx.Response:
    client = httpx.Client(transport=transport)
    return send_with_retries(client, client.build_request("GET", URL), service="svc", **kwargs)  # type: ignore[arg-type]


# --- RateLimiter --------------------------------------------------------------------------


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def test_rate_limiter_spaces_calls_by_the_interval() -> None:
    clock = FakeClock()
    limiter = RateLimiter(1.0, clock=clock, sleep=clock.sleep)
    limiter.acquire()  # first call: no wait
    limiter.acquire()  # immediately after: waits a full second
    clock.now += 0.4
    limiter.acquire()  # 0.4 s later: waits the remaining 0.6 s
    clock.now += 5
    limiter.acquire()  # long after: no wait
    assert clock.sleeps == pytest.approx([1.0, 0.6])


# --- send_with_retries --------------------------------------------------------------------


def test_success_needs_no_retry() -> None:
    sleep = SleepRecorder()
    transport = Scripted(httpx.Response(200, json={"ok": True}))
    assert send(transport, sleep=sleep).json() == {"ok": True}
    assert len(transport.requests) == 1
    assert sleep.calls == []


def test_5xx_is_retried_with_exponential_backoff() -> None:
    sleep = SleepRecorder()
    transport = Scripted(httpx.Response(502), httpx.Response(503), httpx.Response(200, json={}))
    assert send(transport, sleep=sleep).status_code == 200
    assert len(transport.requests) == 3
    assert sleep.calls == [0.5, 1.0]


def test_two_retries_then_a_typed_error() -> None:
    sleep = SleepRecorder()
    transport = Scripted(httpx.Response(500), httpx.Response(500), httpx.Response(500))
    with pytest.raises(UpstreamError, match="HTTP 500") as exc:
        send(transport, sleep=sleep)
    assert exc.value.service == "svc"
    assert len(transport.requests) == 3
    assert sleep.calls == [0.5, 1.0]


def test_timeouts_raise_timeout_error_after_retries() -> None:
    timeout = httpx.ReadTimeout("slow")
    transport = Scripted(timeout, timeout, timeout)
    with pytest.raises(UpstreamTimeoutError):
        send(transport, sleep=SleepRecorder())
    assert len(transport.requests) == 3


def test_network_error_then_success() -> None:
    transport = Scripted(httpx.ConnectError("refused"), httpx.Response(200, json={}))
    assert send(transport, sleep=SleepRecorder()).status_code == 200


def test_429_is_not_retried() -> None:
    sleep = SleepRecorder()
    transport = Scripted(httpx.Response(429))
    with pytest.raises(RateLimitedError):
        send(transport, sleep=sleep)
    assert len(transport.requests) == 1
    assert sleep.calls == []


def test_4xx_is_returned_to_the_caller() -> None:
    transport = Scripted(httpx.Response(400, json={"code": "NoRoute"}))
    assert send(transport, sleep=SleepRecorder()).status_code == 400
    assert len(transport.requests) == 1


def test_limiter_is_acquired_before_every_attempt() -> None:
    limiter = CountingLimiter()
    transport = Scripted(httpx.Response(503), httpx.Response(200, json={}))
    send(transport, sleep=SleepRecorder(), limiter=limiter)
    assert limiter.acquired == 2


# --- Request time budget ------------------------------------------------------------------


def test_spent_budget_raises_before_any_call() -> None:
    clock = FakeClock()
    transport = Scripted(httpx.Response(200, json={}))
    with time_budget(1.0, clock=clock):
        clock.now += 1.5
        with pytest.raises(UpstreamTimeoutError, match="budget"):
            send(transport, sleep=no_sleep, clock=clock)
    assert transport.requests == []


def test_attempt_timeout_is_cut_to_the_time_left() -> None:
    clock = FakeClock()
    transport = Scripted(httpx.Response(200, json={}))
    with time_budget(2.0, clock=clock):
        send(transport, sleep=no_sleep, clock=clock)
    assert transport.requests[0].extensions["timeout"]["read"] == pytest.approx(2.0)


def test_attempt_keeps_its_own_timeout_when_shorter_than_the_budget() -> None:
    clock = FakeClock()
    transport = Scripted(httpx.Response(200, json={}))
    with time_budget(60.0, clock=clock):
        send(transport, sleep=no_sleep, clock=clock)
    assert transport.requests[0].extensions["timeout"]["read"] == pytest.approx(5.0)


def test_no_retry_when_the_backoff_would_pass_the_deadline() -> None:
    clock = FakeClock()
    sleep = SleepRecorder()
    transport = Scripted(httpx.Response(502), httpx.Response(200, json={}))
    with time_budget(0.4, clock=clock), pytest.raises(UpstreamError, match="HTTP 502"):
        send(transport, sleep=sleep, clock=clock)
    assert len(transport.requests) == 1
    assert sleep.calls == []


def test_without_a_budget_the_client_timeout_is_untouched() -> None:
    transport = Scripted(httpx.Response(200, json={}))
    send(transport, sleep=no_sleep)
    assert transport.requests[0].extensions["timeout"]["read"] == pytest.approx(5.0)


def test_budget_reaches_calls_in_worker_threads() -> None:
    clock = FakeClock()
    transport = Scripted(httpx.Response(200, json={}))
    with time_budget(1.0, clock=clock), ThreadPoolExecutor(max_workers=1) as pool:
        clock.now += 2
        future = submit(pool, send, transport, sleep=no_sleep, clock=clock)
        with pytest.raises(UpstreamTimeoutError):
            future.result()
    assert transport.requests == []


# --- Fixture transports -------------------------------------------------------------------


def test_fixture_key_ignores_param_order_and_secrets() -> None:
    a = fixture_key("get", "https://x.test/p?b=2&a=1&access_token=SECRET")
    b = fixture_key("GET", "https://x.test/p?a=1&b=2")
    assert a == b
    assert "SECRET" not in a


def test_missing_fixture_fails_loudly(tmp_path: object) -> None:
    client = httpx.Client(transport=FixtureTransport())
    with pytest.raises(MissingFixtureError, match="WAYFRONT_LIVE_APIS=1"):
        client.get("https://example.test/never-recorded")


def test_recording_then_replaying_round_trips(tmp_path: object) -> None:
    from pathlib import Path

    directory = Path(str(tmp_path))
    inner = Scripted(httpx.Response(200, json={"answer": 42}))
    recorder = RecordingTransport(directory, inner=inner)
    recorder.prefix = "svc/thing"
    url = "https://example.test/api?q=1&access_token=SECRET"
    assert httpx.Client(transport=recorder).get(url).json() == {"answer": 42}

    saved = recorder.saved[0]
    assert saved == directory / "svc" / "thing_01.json"
    assert "SECRET" not in saved.read_text()

    replay = FixtureTransport(directory)
    assert httpx.Client(transport=replay).get(url).json() == {"answer": 42}


def test_conftest_blocks_real_network() -> None:
    with pytest.raises(RuntimeError, match="forbidden"):
        httpx.get("https://example.com")


# --- Per-request call counting -------------------------------------------------------------


def test_calls_are_counted_per_service_including_worker_threads() -> None:
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200)))

    def call(service: str) -> None:
        send_with_retries(client, client.build_request("GET", "https://x.test"), service=service)

    with track_calls() as stats:
        call("osrm")
        with ThreadPoolExecutor(max_workers=2) as pool:
            for f in [submit(pool, call, "nominatim"), submit(pool, call, "nominatim")]:
                f.result()
        stats.add_weather_cache(hits=3, misses=4)
    call("osrm")  # outside the block: not counted

    assert stats.as_dict(("nominatim", "osrm", "open-meteo")) == {
        "nominatim": 2,
        "osrm": 1,
        "open_meteo": 0,
        "weather_cache_hits": 3,
        "weather_cache_misses": 4,
    }


def test_every_retry_attempt_counts_as_a_call() -> None:
    transport = Scripted(httpx.Response(503), httpx.Response(200))
    client = httpx.Client(transport=transport)
    with track_calls() as stats:
        send_with_retries(
            client, client.build_request("GET", "https://x.test"), service="osrm", sleep=no_sleep
        )
    assert stats.calls["osrm"] == 2
