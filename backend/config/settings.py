"""Django settings for Weather-Aware Truck Routing backend."""

import os
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv
from django.core.exceptions import ImproperlyConfigured

# Build paths inside the project: backend/
BASE_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BASE_DIR.parent

# Load root .env without overriding already-set process environment variables
load_dotenv(PROJECT_ROOT / ".env", override=False)

def env_enabled(name):
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes"}


DJANGO_PRODUCTION = env_enabled("DJANGO_PRODUCTION") or env_enabled("RENDER")
DEBUG = not DJANGO_PRODUCTION and env_enabled("DJANGO_DEBUG")
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "").strip()
if not DEBUG and SECRET_KEY in {"", "replace-with-a-secure-random-secret-key", "django-insecure-local-dev-only-weather-truck-routing"}:
    raise ImproperlyConfigured("Set a unique DJANGO_SECRET_KEY when DJANGO_DEBUG is disabled.")
if DEBUG and not SECRET_KEY:
    SECRET_KEY = "django-insecure-local-dev-only-weather-truck-routing"
if DJANGO_PRODUCTION and (len(SECRET_KEY) < 50 or len(set(SECRET_KEY)) < 5):
    raise ImproperlyConfigured("Set a strong DJANGO_SECRET_KEY in the production environment.")

ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get(
        "DJANGO_ALLOWED_HOSTS", "" if DJANGO_PRODUCTION else "localhost,127.0.0.1"
    ).split(",")
    if host.strip()
]
if DJANGO_PRODUCTION and (not ALLOWED_HOSTS or "*" in ALLOWED_HOSTS):
    raise ImproperlyConfigured("Set explicit DJANGO_ALLOWED_HOSTS for production.")

# Render terminates TLS and sends the original scheme in X-Forwarded-Proto.
if DJANGO_PRODUCTION:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = True
    SECURE_REDIRECT_EXEMPT = [r"^api/health/$"]
    SECURE_HSTS_SECONDS = 86400
    CSRF_COOKIE_SECURE = True
    SESSION_COOKIE_SECURE = True

INSTALLED_APPS = [
    "django.contrib.staticfiles",
    "corsheaders",
    "rest_framework",
    "routing_api",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

# No application database models are used in this assessment
DATABASES = {}

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# CORS configuration for React (Vite) dev server
CORS_ALLOWED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get(
        "CORS_ALLOWED_ORIGINS",
        "" if DJANGO_PRODUCTION else "http://localhost:5173,http://127.0.0.1:5173",
    ).split(",")
    if origin.strip()
]
if DJANGO_PRODUCTION and any(urlsplit(origin).scheme != "https" for origin in CORS_ALLOWED_ORIGINS):
    raise ImproperlyConfigured("Set only HTTPS frontend origins in CORS_ALLOWED_ORIGINS for production.")

# Django REST Framework configuration (no auth/user models)
DATA_UPLOAD_MAX_MEMORY_SIZE = 1024 * 1024

REST_FRAMEWORK = {
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "NUM_PROXIES": 0,
    "DEFAULT_THROTTLE_RATES": {
        "geocode": "60/min",
        "routes": "10/min",
        "plan": "5/min",
        "corridor": "10/min",
    },
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": [],
    "UNAUTHENTICATED_USER": None,
    "EXCEPTION_HANDLER": "routing_api.exceptions.custom_exception_handler",
}
if DJANGO_PRODUCTION:
    REST_FRAMEWORK["DEFAULT_RENDERER_CLASSES"] = ["rest_framework.renderers.JSONRenderer"]

UPSTASH_REDIS_REST_URL = os.environ.get("UPSTASH_REDIS_REST_URL", "").strip().rstrip("/")
UPSTASH_REDIS_REST_TOKEN = os.environ.get("UPSTASH_REDIS_REST_TOKEN", "").strip()
if DJANGO_PRODUCTION or UPSTASH_REDIS_REST_URL or UPSTASH_REDIS_REST_TOKEN:
    redis_url = urlsplit(UPSTASH_REDIS_REST_URL)
    if (
        redis_url.scheme != "https"
        or not redis_url.hostname
        or redis_url.username is not None
        or redis_url.path
        or redis_url.query
        or redis_url.fragment
        or not UPSTASH_REDIS_REST_TOKEN
    ):
        raise ImproperlyConfigured("Configure an HTTPS Upstash REST base URL and a write-capable REST token.")


def quota_limits(name, default):
    try:
        limits = tuple(int(limit) for limit in os.environ.get(name, default).split(","))
    except ValueError:
        limits = ()
    if len(limits) != 3 or not all(0 < limit <= 1_000_000_000 for limit in limits):
        raise ImproperlyConfigured(f"{name} must contain three positive integer budgets: minute,hour,day.")
    return limits


UPSTREAM_QUOTA_LIMITS = {
    "tomtom-routing": quota_limits("UPSTREAM_QUOTA_TOMTOM_ROUTING", "12,60,150"),
    "tomtom-geocoding": quota_limits("UPSTREAM_QUOTA_TOMTOM_GEOCODING", "45,140,350"),
    "open-meteo": quota_limits("UPSTREAM_QUOTA_OPEN_METEO", "160,700,2200"),
    "visual-crossing": quota_limits("UPSTREAM_QUOTA_VISUAL_CROSSING", "150,450,900"),
}

# External API configuration
TOMTOM_API_KEY = os.environ.get("TOMTOM_API_KEY", "").strip()
TOMTOM_GEOCODE_BASE_URL = "https://api.tomtom.com/search/2/geocode"
TOMTOM_ROUTING_BASE_URL = "https://api.tomtom.com/routing/1/calculateRoute"
VISUAL_CROSSING_API_KEY = os.environ.get("VISUAL_CROSSING_API_KEY", "").strip()
VISUAL_CROSSING_BASE_URL = "https://weather.visualcrossing.com/VisualCrossingWebServices/rest/services/timeline"
EXTERNAL_API_TIMEOUT_SECONDS = int(os.environ.get("EXTERNAL_API_TIMEOUT_SECONDS", "25"))
