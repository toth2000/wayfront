"""Django settings for Haulcast. Everything configurable comes from environment variables."""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _env_bool(name: str, default: bool = False) -> bool:
    return os.environ.get(name, "1" if default else "0").strip().lower() in {"1", "true", "yes"}


SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "dev-only-insecure-key")
DEBUG = _env_bool("DJANGO_DEBUG", default=False)
ALLOWED_HOSTS = [
    h for h in os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h
]

INSTALLED_APPS = [
    "rest_framework",
    "routing",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

# No database: the app is stateless.
DATABASES: dict[str, dict[str, str]] = {}

USE_TZ = True
TIME_ZONE = "UTC"

REST_FRAMEWORK = {
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": [],
    "UNAUTHENTICATED_USER": None,
}

# Routing APIs return car travel times; trucks are slower.
TRUCK_DURATION_FACTOR = float(os.environ.get("TRUCK_DURATION_FACTOR", "1.10"))
HAULCAST_LIVE_APIS = _env_bool("HAULCAST_LIVE_APIS", default=False)
MAPBOX_TOKEN = os.environ.get("MAPBOX_TOKEN", "")
# Nominatim's usage policy requires a User-Agent that identifies the application.
HAULCAST_USER_AGENT = os.environ.get(
    "HAULCAST_USER_AGENT", "Haulcast/1.0 (+https://github.com/toth2000/haulcast)"
)
# Nominatim countrycodes filter (comma-separated ISO codes). Empty = worldwide.
HAULCAST_GEOCODE_COUNTRIES = os.environ.get("HAULCAST_GEOCODE_COUNTRIES", "us").strip()
