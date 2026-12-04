"""Django settings for Wayfront. Everything configurable comes from environment variables."""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _env_bool(name: str, default: bool = False) -> bool:
    return os.environ.get(name, "1" if default else "0").strip().lower() in {"1", "true", "yes"}


_DEV_SECRET_KEY = "dev-only-insecure-key"
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", _DEV_SECRET_KEY)
DEBUG = _env_bool("DJANGO_DEBUG", default=False)
ALLOWED_HOSTS = [
    h for h in os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h
]

# A deployed instance must never run on the public dev key. Tests and local dev run with fixtures,
# so only a live configuration is held to this.
if _env_bool("WAYFRONT_LIVE_APIS") and not DEBUG and SECRET_KEY == _DEV_SECRET_KEY:
    raise RuntimeError("DJANGO_SECRET_KEY must be set when serving live APIs with DEBUG off")

# API Gateway terminates TLS and forwards the original scheme.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

INSTALLED_APPS = [
    "corsheaders",
    "rest_framework",
    "routing",
]

# CORS goes first so even responses generated further down (e.g. CommonMiddleware redirects)
# carry the headers. GZip comes before anything else that writes the body, so it compresses
# the final response; route geometry and heatmap frames compress well.
MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "config.middleware.TimingAllowOriginMiddleware",
    "django.middleware.gzip.GZipMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

# No database: the app is stateless.
DATABASES: dict[str, dict[str, str]] = {}

USE_TZ = True
TIME_ZONE = "UTC"
# English-only API; the deploy package drops Django's translation catalogs.
USE_I18N = False

REST_FRAMEWORK = {
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": [],
    "UNAUTHENTICATED_USER": None,
    "EXCEPTION_HANDLER": "routing.api.exceptions.handle_exception",
}

CORS_ALLOWED_ORIGINS = [
    o.strip()
    for o in os.environ.get("WAYFRONT_CORS_ORIGINS", "http://localhost:5173").split(",")
    if o.strip()
]
# Cross-origin scripts can read only CORS-safelisted response headers. Server-Timing must be
# exposed for fetch() to read it; Timing-Allow-Origin (TimingAllowOriginMiddleware) covers the
# Resource Timing API. Both are sent to the allowed origins only.
CORS_EXPOSE_HEADERS = ["Server-Timing"]

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "loggers": {"routing": {"handlers": ["console"], "level": "INFO", "propagate": False}},
}

# Routing APIs return car travel times; trucks are slower.
TRUCK_DURATION_FACTOR = float(os.environ.get("TRUCK_DURATION_FACTOR", "1.10"))
WAYFRONT_LIVE_APIS = _env_bool("WAYFRONT_LIVE_APIS", default=False)
MAPBOX_TOKEN = os.environ.get("MAPBOX_TOKEN", "")
# Nominatim's usage policy requires a User-Agent that identifies the application.
WAYFRONT_USER_AGENT = os.environ.get(
    "WAYFRONT_USER_AGENT", "Wayfront/1.0 (+https://github.com/toth2000/wayfront)"
)
# Nominatim countrycodes filter (comma-separated ISO codes). Empty = worldwide.
WAYFRONT_GEOCODE_COUNTRIES = os.environ.get("WAYFRONT_GEOCODE_COUNTRIES", "us").strip()
