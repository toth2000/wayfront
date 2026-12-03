"""Record the HTTP fixtures the test suite replays. Makes ~10 live calls in total.

    HAULCAST_LIVE_APIS=1 python scripts/record_fixtures.py [--geocoding-only]

Overwrites routing/tests/fixtures/. Respects every usage policy: Nominatim and OSRM go through
the process-wide 1 req/s limiters, and weather is one batched Open-Meteo call for the trip's
deduped 0.1 degree cells (50 mi spacing) plus one single-location call.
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
from routing.clients.fixtures import FIXTURES_DIR, RecordingTransport
from routing.clients.geocoding_api import DEFAULT_COUNTRY_CODES, NominatimClient
from routing.clients.routing_api import OSRMProvider, RouteFinder
from routing.clients.weather_api import OpenMeteoClient, floor_hour
from routing.domain.checkpoints import METERS_PER_MILE, build_checkpoints

ORIGIN, DESTINATION = "Denver, CO", "Chicago, IL"
NOT_FOUND_QUERY = "Qwxzv Plmkt, Zz 00000"
INTERVAL_MILES = 50


def record_geocoding(rec: RecordingTransport, user_agent: str) -> tuple[LatLon, LatLon]:
    geocoder = NominatimClient(
        transport=rec,
        user_agent=user_agent,
        country_codes=os.environ.get("HAULCAST_GEOCODE_COUNTRIES", DEFAULT_COUNTRY_CODES),
    )
    rec.prefix = "nominatim/denver"
    origin = geocoder.geocode(ORIGIN)
    rec.prefix = "nominatim/chicago"
    destination = geocoder.geocode(DESTINATION)
    rec.prefix = "nominatim/not_found"
    with contextlib.suppress(GeocodingNotFoundError):
        geocoder.geocode(NOT_FOUND_QUERY)
    return LatLon(origin.lat, origin.lon), LatLon(destination.lat, destination.lon)


def main() -> None:
    if os.environ.get("HAULCAST_LIVE_APIS") != "1":
        sys.exit("Refusing to call live APIs: set HAULCAST_LIVE_APIS=1 to record fixtures.")
    user_agent = os.environ.get("HAULCAST_USER_AGENT", DEFAULT_USER_AGENT)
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
