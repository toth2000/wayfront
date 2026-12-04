from django.test import Client

from routing.tests.api.test_plan_integration import server_timing


def test_suggestions_for_a_recorded_query(api: Client) -> None:
    response = api.get("/api/places", {"q": "den"})
    assert response.status_code == 200
    data = response.json()
    assert len(data) == 6
    assert data[0] == {
        "label": "Denver, CO",
        "name": "Denver",
        "state": "CO",
        "lat": data[0]["lat"],
        "lon": data[0]["lon"],
    }
    assert server_timing(response["Server-Timing"])["calls_photon"] == "desc=1"


def test_limit_and_cache(api: Client) -> None:
    api.get("/api/places", {"q": "chi"})
    response = api.get("/api/places", {"q": "Chi ", "limit": 2})
    assert [p["label"] for p in response.json()] == ["Chicago, IL", "Chico, CA"]
    assert server_timing(response["Server-Timing"])["calls_photon"] == "desc=0"


def test_bad_queries_are_a_400(api: Client) -> None:
    for params in ({"q": "de"}, {"q": "  de  "}, {"q": "x" * 201}, {}, {"q": "den", "limit": 11}):
        response = api.get("/api/places", params)
        assert response.status_code == 400, params
        assert "error" in response.json()


def test_unrecorded_query_offline_is_a_503(api: Client) -> None:
    response = api.get("/api/places", {"q": "omaha"})
    assert response.status_code == 503
    assert "Offline mode" in response.json()["error"]
