import pytest

from routing.services import timezones
from routing.services.timezones import timezone_at
from routing.tests.clients.helpers import DESTINATION, ORIGIN


@pytest.mark.parametrize(
    ("lat", "lon", "zone"),
    [
        (ORIGIN.lat, ORIGIN.lon, "America/Denver"),
        (DESTINATION.lat, DESTINATION.lon, "America/Chicago"),
        # Border and exception cases a coarse lookup would get wrong.
        (31.7619, -106.4850, "America/Denver"),  # El Paso, TX: Mountain, unlike the rest of TX
        (31.6904, -106.4245, "America/Ciudad_Juarez"),  # across the Rio Grande
        (33.4484, -112.0740, "America/Phoenix"),  # Arizona: no DST
        (36.1350, -111.2399, "America/Denver"),  # Navajo Nation: observes DST
        (30.4213, -87.2169, "America/Chicago"),  # Pensacola: Central, unlike most of FL
        (37.9514, -86.7678, "America/Indiana/Tell_City"),
    ],
)
def test_zone_at_known_places(lat: float, lon: float, zone: str) -> None:
    found = timezone_at(lat, lon)
    assert found is not None and found.key == zone


def test_open_sea_gets_its_nautical_zone() -> None:
    found = timezone_at(25.0, -90.0)  # Gulf of Mexico
    assert found is not None and found.key == "Etc/GMT+6"


def test_no_zone_name_means_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(timezones, "get_tz", lambda _lon, _lat: "")
    assert timezone_at(40.0, -100.0) is None


def test_zone_missing_from_the_system_means_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(timezones, "get_tz", lambda _lon, _lat: "Nowhere/Imaginary")
    assert timezone_at(40.0, -100.0) is None
