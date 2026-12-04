"""Record the HTTP fixtures the test suite replays. Makes ~10 live calls in total.

    WAYFRONT_LIVE_APIS=1 python scripts/record_fixtures.py \
        [--geocoding-only | --heatmap-only | --weather-only MILES | --places-only]

Overwrites routing/tests/fixtures/. Respects every usage policy: Nominatim and OSRM go through
the process-wide 1 req/s limiters, and weather is one batched Open-Meteo call for the trip's
deduped 0.1 degree cells (50 mi spacing), one single-location call and one heatmap call for
the trip's corridor. ``--weather-only 10`` adds the batched weather call for another checkpoint
spacing of the recorded trip, so the offline app can plan it too. ``--places-only`` records the
place suggestions for the queries the offline app can autocomplete (one Photon call each).
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from routing.clients.base import DEFAULT_USER_AGENT, GeocodingNotFoundError, LatLon
from routing.clients.fixtures import FIXTURES_DIR, FixtureTransport, RecordingTransport
from routing.clients.geocoding_api import DEFAULT_COUNTRY_CODES, NominatimClient
from routing.clients.places_api import PhotonClient
from routing.clients.routing_api import OSRMProvider, Route, RouteFinder
from routing.clients.weather_api import OpenMeteoClient, floor_hour
from routing.domain.checkpoints import METERS_PER_MILE, build_checkpoints
from routing.services.geometry import CONTINENTAL_US, bbox_of, buffer_bbox
from routing.services.heatmap import build_heatmap
from routing.services.trip_planner import CORRIDOR_BUFFER_MILES

ORIGIN, DESTINATION = "Denver, CO", "Chicago, IL"
NOT_FOUND_QUERY = "Qwxzv Plmkt, Zz 00000"
INTERVAL_MILES = 50
PLACE_QUERIES = ("den", "chi")


def record_geocoding(rec: RecordingTransport, user_agent: str) -> tuple[LatLon, LatLon]:
    geocoder = NominatimClient(
        transport=rec,
        user_agent=user_agent,
        country_codes=os.environ.get("WAYFRONT_GEOCODE_COUNTRIES", DEFAULT_COUNTRY_CODES),
    )
    rec.prefix = "nominatim/denver"
    origin = geocoder.geocode(ORIGIN)
    rec.prefix = "nominatim/chicago"
    destination = geocoder.geocode(DESTINATION)
    rec.prefix = "nominatim/not_found"
    with contextlib.suppress(GeocodingNotFoundError):
        geocoder.geocode(NOT_FOUND_QUERY)
    return LatLon(origin.lat, origin.lon), LatLon(destination.lat, destination.lon)


def record_heatmap(
    rec: RecordingTransport, user_agent: str, routes: list[Route], departure: datetime
) -> None:
    corridor = buffer_bbox(bbox_of(r.geometry.coordinates for r in routes), CORRIDOR_BUFFER_MILES)
    rec.prefix = "open_meteo/denver_chicago_heatmap"
    weather = OpenMeteoClient(transport=rec, user_agent=user_agent)
    heatmap = build_heatmap(weather, corridor, departure, load_lbs=35_000)
    print(f"heatmap: {len(heatmap.grid)} points, {weather.calls} call(s), bbox {corridor}")


def _recorded_routes(trip: dict[str, object]) -> list[Route]:
    origin = LatLon(trip["origin"]["lat"], trip["origin"]["lon"])  # type: ignore[index]
    destination = LatLon(trip["destination"]["lat"], trip["destination"]["lon"])  # type: ignore[index]
    replay = OSRMProvider(transport=FixtureTransport(), limiter=None)
    return RouteFinder(replay).find_routes(origin, destination)


def record_weather_for_interval(rec: RecordingTransport, user_agent: str, miles: int) -> None:
    """Replays the recorded routes; only the batched Open-Meteo call is live."""
    trip = json.loads((FIXTURES_DIR / "trips" / "denver_chicago.json").read_text())
    departure = datetime.fromisoformat(trip["departure_iso"])
    recorded_at = datetime.fromisoformat(trip["recorded_at"])
    queries = [
        (cp.lat, cp.lon, cp.eta)
        for route in _recorded_routes(trip)
        for cp in build_checkpoints(route.geometry, miles, departure)
    ]
    prefix = f"denver_chicago_{miles}mi"
    for old in (FIXTURES_DIR / "open_meteo").glob(f"{prefix}_*.json"):
        old.unlink()
    rec.prefix = f"open_meteo/{prefix}"
    # The offline app pins its clock to the recording time; the forecast horizon must match.
    weather = OpenMeteoClient(transport=rec, user_agent=user_agent, now=lambda: recorded_at)
    samples = weather.samples_at(queries)
    print(
        f"{miles} mi: {len(queries)} checkpoints, {weather.locations_requested} locations, "
        f"{weather.calls} call(s), {sum(s is None for s in samples)} without forecast"
    )


def record_places(rec: RecordingTransport, user_agent: str) -> None:
    shutil.rmtree(FIXTURES_DIR / "photon", ignore_errors=True)
    places = PhotonClient(transport=rec, user_agent=user_agent, search_box=CONTINENTAL_US)
    for query in PLACE_QUERIES:
        rec.prefix = f"photon/{query}"
        labels = [s.label for s in places.suggest(query)]
        print(f"{query!r}: {labels}")


def main() -> None:
    if os.environ.get("WAYFRONT_LIVE_APIS") != "1":
        sys.exit("Refusing to call live APIs: set WAYFRONT_LIVE_APIS=1 to record fixtures.")
    user_agent = os.environ.get("WAYFRONT_USER_AGENT", DEFAULT_USER_AGENT)
    rec = RecordingTransport(FIXTURES_DIR)

    if "--geocoding-only" in sys.argv:
        # Re-record the 3 Nominatim calls; the routes and weather stay valid only if the
        # geocoded points did not move.
        shutil.rmtree(FIXTURES_DIR / "nominatim", ignore_errors=True)
        origin, destination = record_geocoding(rec, user_agent)
        trip = json.loads((FIXTURES_DIR / "trips" / "denver_chicago.json").read_text())
        recorded = (
            LatLon(trip["origin"]["lat"], trip["origin"]["lon"]),
            LatLon(trip["destination"]["lat"], trip["destination"]["lon"]),
        )
        if (origin, destination) != recorded:
            sys.exit(f"Geocoded points moved ({origin}, {destination}): re-record everything.")
        print(f"{len(rec.saved)} live calls recorded; points unchanged.")
        return

    if "--weather-only" in sys.argv:
        miles = int(sys.argv[sys.argv.index("--weather-only") + 1])
        record_weather_for_interval(rec, user_agent, miles)
        print(f"{len(rec.saved)} live call(s) recorded.")
        return

    if "--places-only" in sys.argv:
        record_places(rec, user_agent)
        print(f"{len(rec.saved)} live call(s) recorded.")
        return

    if "--heatmap-only" in sys.argv:
        # Replays the recorded routes, so only the one Open-Meteo call is live.
        trip = json.loads((FIXTURES_DIR / "trips" / "denver_chicago.json").read_text())
        routes = _recorded_routes(trip)
        for old in (FIXTURES_DIR / "open_meteo").glob("denver_chicago_heatmap_*.json"):
            old.unlink()
        record_heatmap(rec, user_agent, routes, datetime.fromisoformat(trip["departure_iso"]))
        print(f"{len(rec.saved)} live call(s) recorded.")
        return

    for sub in ("nominatim", "osrm", "open_meteo", "trips"):
        shutil.rmtree(FIXTURES_DIR / sub, ignore_errors=True)
    recorded_at = datetime.now(UTC)

    origin, destination = record_geocoding(rec, user_agent)

    rec.prefix = "osrm/denver_chicago"
    finder = RouteFinder(OSRMProvider(transport=rec, user_agent=user_agent))
    routes = finder.find_routes(origin, destination)

    departure = floor_hour(recorded_at) + timedelta(hours=2)
    queries = [
        (cp.lat, cp.lon, cp.eta)
        for route in routes
        for cp in build_checkpoints(route.geometry, INTERVAL_MILES, departure)
    ]
    rec.prefix = "open_meteo/denver_chicago_50mi"
    weather = OpenMeteoClient(transport=rec, user_agent=user_agent)
    samples = weather.samples_at(queries)

    rec.prefix = "open_meteo/single_location"
    OpenMeteoClient(transport=rec, user_agent=user_agent).hourly(
        [origin], departure, departure + timedelta(hours=2)
    )

    record_heatmap(rec, user_agent, routes, departure)

    trip = {
        "recorded_at": recorded_at.isoformat(),
        "origin": {"query": ORIGIN, "lat": origin.lat, "lon": origin.lon},
        "destination": {"query": DESTINATION, "lat": destination.lat, "lon": destination.lon},
        "not_found_query": NOT_FOUND_QUERY,
        "departure_iso": departure.isoformat(),
        "interval_miles": INTERVAL_MILES,
        "routes": [
            {
                "distance_mi": round(r.distance_m / METERS_PER_MILE, 1),
                "car_duration_h": round(r.duration_s / 3600, 2),
                "synthetic": r.synthetic,
                "via": r.via,
            }
            for r in routes
        ],
        "weather_queries": len(queries),
        "weather_locations": weather.locations_requested,
        "weather_calls": weather.calls,
        "unknown_samples": sum(s is None for s in samples),
    }
    (FIXTURES_DIR / "trips").mkdir(parents=True, exist_ok=True)
    (FIXTURES_DIR / "trips" / "denver_chicago.json").write_text(json.dumps(trip, indent=2) + "\n")

    print(json.dumps(trip, indent=2))
    print(f"\n{len(rec.saved)} live calls recorded:")
    for path in rec.saved:
        print(f"  {path.relative_to(FIXTURES_DIR)}  ({path.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
