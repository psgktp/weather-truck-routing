"""External API configuration and secret redaction helpers."""

from __future__ import annotations

import re
from dataclasses import dataclass

from django.conf import settings

from routing_api.exceptions import MissingApiCredentialsError

PLACEHOLDER_KEYS = {
    "",
    "your_tomtom_api_key_here",
    "your_visual_crossing_api_key_here",
    "changeme",
    "placeholder",
}


@dataclass(frozen=True)
class TomTomConfig:
    api_key: str
    geocode_base_url: str
    routing_base_url: str
    timeout_seconds: int


@dataclass(frozen=True)
class VisualCrossingConfig:
    api_key: str
    base_url: str
    timeout_seconds: int


def is_tomtom_configured() -> bool:
    """Return True if a non-placeholder TomTom API key is configured."""
    key = getattr(settings, "TOMTOM_API_KEY", "").strip()
    return key.lower() not in PLACEHOLDER_KEYS


def is_visual_crossing_configured() -> bool:
    """Return True if a non-placeholder Visual Crossing API key is configured."""
    key = getattr(settings, "VISUAL_CROSSING_API_KEY", "").strip()
    return key.lower() not in PLACEHOLDER_KEYS


def get_visual_crossing_config() -> VisualCrossingConfig:
    """Return validated Visual Crossing config or raise MissingApiCredentialsError."""
    api_key = getattr(settings, "VISUAL_CROSSING_API_KEY", "").strip()
    if api_key.lower() in PLACEHOLDER_KEYS:
        raise MissingApiCredentialsError(
            "Fallback weather service credentials are not configured on the server."
        )

    return VisualCrossingConfig(
        api_key=api_key,
        base_url=getattr(
            settings,
            "VISUAL_CROSSING_BASE_URL",
            "https://weather.visualcrossing.com/VisualCrossingWebServices/rest/services/timeline",
        ).rstrip("/"),
        timeout_seconds=int(getattr(settings, "EXTERNAL_API_TIMEOUT_SECONDS", 25)),
    )


def get_tomtom_config() -> TomTomConfig:
    """Return validated TomTom configuration or raise MissingApiCredentialsError."""
    api_key = getattr(settings, "TOMTOM_API_KEY", "").strip()
    if api_key.lower() in PLACEHOLDER_KEYS:
        raise MissingApiCredentialsError(
            "TomTom API credentials are not configured on the server."
        )

    return TomTomConfig(
        api_key=api_key,
        geocode_base_url=getattr(
            settings, "TOMTOM_GEOCODE_BASE_URL", "https://api.tomtom.com/search/2/geocode"
        ).rstrip("/"),
        routing_base_url=getattr(
            settings, "TOMTOM_ROUTING_BASE_URL", "https://api.tomtom.com/routing/1/calculateRoute"
        ).rstrip("/"),
        timeout_seconds=int(getattr(settings, "EXTERNAL_API_TIMEOUT_SECONDS", 25)),
    )


def redact_secrets(text: str, secret: str = "") -> str:
    """Redact API keys and query credentials from any string."""
    redacted = re.sub(r"(key=)[^&\s\"']+", r"\1***REDACTED***", text, flags=re.IGNORECASE)
    if secret:
        redacted = redacted.replace(secret, "***REDACTED***")
    return redacted
