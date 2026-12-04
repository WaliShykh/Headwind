import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BASE_DIR.parent
FRONTEND_DIST = Path(os.environ.get("FRONTEND_DIST", REPO_DIR / "frontend" / "dist"))


def _spa_headers(headers, path, url):
    if path.endswith(".html"):
        headers["Cache-Control"] = "no-cache"


def env_bool(name: str, default: bool = False) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


DEBUG = env_bool("DJANGO_DEBUG", False)
# The app signs nothing (no sessions, no auth), so an ephemeral random key is a
# safe default; set DJANGO_SECRET_KEY anyway in production.
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY") or __import__("secrets").token_urlsafe(50)

ALLOWED_HOSTS = [
    h.strip() for h in os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h.strip()
]
if os.environ.get("RENDER_EXTERNAL_HOSTNAME"):
    ALLOWED_HOSTS.append(os.environ["RENDER_EXTERNAL_HOSTNAME"])
CSRF_TRUSTED_ORIGINS = [f"https://{h}" for h in ALLOWED_HOSTS if h not in {"localhost", "127.0.0.1"}]

INSTALLED_APPS = [
    "rest_framework",
    "planner",
]

MIDDLEWARE = [
    "planner.middleware.RequestIdMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.middleware.gzip.GZipMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
TEMPLATES = []

DATABASES = {}

USE_TZ = True
TIME_ZONE = "UTC"
USE_I18N = False

STATIC_URL = "/static/"
STATIC_ROOT = None
WHITENOISE_ROOT = FRONTEND_DIST if FRONTEND_DIST.exists() else None
WHITENOISE_INDEX_FILE = True
WHITENOISE_AUTOREFRESH = DEBUG
WHITENOISE_MAX_AGE = 3600
WHITENOISE_ADD_HEADERS_FUNCTION = _spa_headers
WHITENOISE_IMMUTABLE_FILE_TEST = r"^.+[.-][0-9a-zA-Z_-]{8,12}\..+$"

REDIS_URL = os.environ.get("REDIS_URL")
if REDIS_URL:
    CACHES = {
        "default": {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": REDIS_URL, "TIMEOUT": 600},
        "plans": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": REDIS_URL,
            "TIMEOUT": 600,
            "KEY_PREFIX": "plans",
        },
    }
else:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "planner",
            "TIMEOUT": 600,
            "OPTIONS": {"MAX_ENTRIES": int(os.environ.get("CACHE_MAX_ENTRIES", "12000"))},
        },
        "plans": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "plans",
            "TIMEOUT": 600,
            "OPTIONS": {"MAX_ENTRIES": int(os.environ.get("PLAN_CACHE_MAX_ENTRIES", "300"))},
        },
    }

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.AllowAny"],
    "UNAUTHENTICATED_USER": None,
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["planner.api.parsers.BoundedJSONParser"],
    "DEFAULT_THROTTLE_CLASSES": ["rest_framework.throttling.ScopedRateThrottle"],
    "DEFAULT_THROTTLE_RATES": {
        "plans": os.environ.get("THROTTLE_PLANS", "20/min"),
        "geocode": os.environ.get("THROTTLE_GEOCODE", "90/min"),
    },
    # Closed by default: 0 keys throttles on the socket address. None (DRF's
    # default) would key on the whole client-sent X-Forwarded-For, which any
    # client can forge to dodge the limits. Behind a proxy set the hop count.
    "NUM_PROXIES": int(os.environ.get("TRUSTED_PROXIES") or 0),
    "EXCEPTION_HANDLER": "planner.api.errors.exception_handler",
}

PLANNER = {
    "VALHALLA_URL": os.environ.get("VALHALLA_URL", "https://valhalla1.openstreetmap.de"),
    "VALHALLA_MAX_DISTANCE_KM": float(os.environ.get("VALHALLA_MAX_DISTANCE_KM", "1490")),
    "OSRM_URL": os.environ.get("OSRM_URL", "https://router.project-osrm.org"),
    "OPEN_METEO_URL": os.environ.get("OPEN_METEO_URL", "https://api.open-meteo.com"),
    "OPEN_METEO_API_KEY": os.environ.get("OPEN_METEO_API_KEY", ""),
    "PHOTON_URL": os.environ.get("PHOTON_URL", "https://photon.komoot.io"),
    "USER_AGENT": "weather-truck-routing/1.0",
    "ROUTING_TIMEOUT_S": float(os.environ.get("ROUTING_TIMEOUT_S", "12")),
    "WEATHER_TIMEOUT_S": float(os.environ.get("WEATHER_TIMEOUT_S", "10")),
    "GEOCODE_TIMEOUT_S": float(os.environ.get("GEOCODE_TIMEOUT_S", "4")),
    "PLAN_TTL_S": 600,
    "ROUTES_TTL_S": 1800,
    "WEATHER_TTL_S": 3600,
    "GEOCODE_TTL_S": 86400,
    "WEATHER_BATCH_SIZE": 100,
    "WEATHER_CONCURRENCY": 4,
    "HEATMAP_MAX_CELLS": int(os.environ.get("HEATMAP_MAX_CELLS", "180")),
    # Locations per window (seconds -> limit) this app may ask Open-Meteo for:
    # ~90% of the free tier's 600/min, 5,000/h, 10,000/day. A plan that would
    # exceed them answers WEATHER_RATE_LIMITED without calling. Not applied
    # with an API key (paid plans have their own, much larger limits).
    "OPEN_METEO_QUOTA": {} if os.environ.get("OPEN_METEO_API_KEY") else {60: 540, 3600: 4500, 86400: 9000},
    "PHOTON_QUOTA": {60: int(os.environ.get("PHOTON_PER_MIN", "120"))},
    "MAX_ROUTE_MI": 3000,
    # A plan (routes + weather) must finish within this many seconds; routing
    # gets the budget minus WEATHER_RESERVE_S. Keep below gunicorn's --timeout.
    "PLAN_BUDGET_S": float(os.environ.get("PLAN_BUDGET_S", "25")),
    "WEATHER_RESERVE_S": float(os.environ.get("WEATHER_RESERVE_S", "8")),
    # Uncached plans computed at once. Plan compute is CPU-bound under the GIL,
    # so more than ~2 per CPU only makes every plan slower; the other gunicorn
    # threads stay free for cached plans, geocoding and health checks.
    "MAX_CONCURRENT_PLANS": int(os.environ.get("MAX_CONCURRENT_PLANS", "2")),
    "ADDONS_ENABLED": os.environ.get("ADDONS_ENABLED", "hos,parking,departure_window,night"),
    "ADDON_BUDGET_MS": int(os.environ.get("ADDON_BUDGET_MS", "2000")),
    "HOS_MAX_SLIP_S": 6 * 3600,
    "PARKING_DATA_PATH": os.environ.get(
        "PARKING_DATA_PATH", str(BASE_DIR / "planner" / "data" / "truck_parking.json.gz")
    ),
    "PARKING_BACK_MI": 60.0,
    "PARKING_CORRIDOR_MI": 3.0,
    "PARKING_DETOUR_FACTOR": 1.3,
    "PARKING_PER_STOP": 5,
}

SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
X_FRAME_OPTIONS = "DENY"
if not DEBUG:
    SECURE_SSL_REDIRECT = env_bool("SECURE_SSL_REDIRECT", False)
    SECURE_HSTS_SECONDS = int(os.environ.get("SECURE_HSTS_SECONDS", "0"))
SECURE_REDIRECT_EXEMPT = [r"^api/health$", r"^api/ready$"]

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"request_id": {"()": "planner.logging.RequestIdFilter"}},
    "formatters": {"json": {"()": "planner.logging.JsonFormatter"}},
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "json", "filters": ["request_id"]},
    },
    "root": {"handlers": ["console"], "level": os.environ.get("LOG_LEVEL", "INFO")},
    "loggers": {
        "django.request": {"level": "ERROR"},
        "django.server": {"level": "WARNING"},
        "httpx": {"level": "WARNING"},
        "django.security.DisallowedHost": {"level": "CRITICAL"},
    },
}
