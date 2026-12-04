import gzip
import json

from django.test import Client

from routing.tests.api.conftest import ALLOWED_ORIGIN, plan_body

OTHER_ORIGIN = "https://evil.example"


def post_plan(api: Client, **headers: str) -> object:
    return api.post("/api/plan", plan_body(), content_type="application/json", headers=headers)


def test_allowed_origin_gets_cors_and_timing_allow_origin(api: Client) -> None:
    response = post_plan(api, Origin=ALLOWED_ORIGIN)
    assert response["Access-Control-Allow-Origin"] == ALLOWED_ORIGIN  # type: ignore[index]
    assert response["Timing-Allow-Origin"] == ALLOWED_ORIGIN  # type: ignore[index]
    assert response["Access-Control-Expose-Headers"] == "Server-Timing"  # type: ignore[index]
    assert response.has_header("Server-Timing")  # type: ignore[attr-defined]
    assert "Origin" in response["Vary"]  # type: ignore[index]


def test_other_origins_get_neither(api: Client) -> None:
    response = post_plan(api, Origin=OTHER_ORIGIN)
    assert not response.has_header("Access-Control-Allow-Origin")  # type: ignore[attr-defined]
    assert not response.has_header("Timing-Allow-Origin")  # type: ignore[attr-defined]
    assert not response.has_header("Access-Control-Expose-Headers")  # type: ignore[attr-defined]


def test_no_origin_gets_no_exposed_headers(api: Client) -> None:
    assert not post_plan(api).has_header("Access-Control-Expose-Headers")  # type: ignore[attr-defined]


def test_timing_allow_origin_on_errors_too(api: Client) -> None:
    response = api.post(
        "/api/plan", {}, content_type="application/json", headers={"Origin": ALLOWED_ORIGIN}
    )
    assert response.status_code == 400
    assert response["Timing-Allow-Origin"] == ALLOWED_ORIGIN


def test_cors_preflight(api: Client) -> None:
    response = api.options(
        "/api/plan",
        headers={
            "Origin": ALLOWED_ORIGIN,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert response.status_code == 200
    assert response["Access-Control-Allow-Origin"] == ALLOWED_ORIGIN
    assert "content-type" in response["Access-Control-Allow-Headers"]


def test_responses_are_gzipped_when_asked(api: Client) -> None:
    plain = post_plan(api)
    zipped = post_plan(api, **{"Accept-Encoding": "gzip"})
    assert zipped["Content-Encoding"] == "gzip"  # type: ignore[index]
    assert json.loads(gzip.decompress(zipped.content)) == json.loads(plain.content)  # type: ignore[attr-defined]
    assert len(zipped.content) < len(plain.content) / 3  # type: ignore[attr-defined]
