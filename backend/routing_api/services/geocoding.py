"""TomTom Geocoding service."""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote

import requests

from routing_api.exceptions import (
    ExternalServiceError,
    UnexpectedUpstreamResponseError,
    UpstreamAuthError,
    UpstreamRateLimitError,
    UpstreamTimeoutError,
)
from routing_api.services.config import get_tomtom_config, redact_secrets
from routing_api.services.quota import reserve_upstream_quota

logger = logging.getLogger(__name__)


def _raise_for_upstream_status(status_code: int, service_label: str) -> None:
    if status_code in (401, 403):
        raise UpstreamAuthError(f"{service_label} authentication failed.")
    if status_code == 429:
        raise UpstreamRateLimitError(
            f"{service_label} rate limit exceeded. Please try again shortly."
        )
    if status_code >= 500:
        raise ExternalServiceError(
            f"{service_label} is temporarily unavailable (upstream {status_code})."
        )
    raise ExternalServiceError(
        f"{service_label} returned an unexpected status ({status_code})."
    )


def geocode_address(query: str, limit: int = 5) -> list[dict[str, Any]]:
    """Geocode a location query via TomTom Search v2 Geocode API."""
    cfg = get_tomtom_config()
    encoded_query = quote(query.strip(), safe="")
    url = f"{cfg.geocode_base_url}/{encoded_query}.json"
    params = {
        "key": cfg.api_key,
        "limit": limit,
    }

    reserve_upstream_quota("tomtom-geocoding")
    try:
        response = requests.get(
            url,
            params=params,
            timeout=cfg.timeout_seconds,
            verify=True,
            allow_redirects=False,
            headers={"Accept": "application/json"},
        )
    except requests.Timeout as exc:
        logger.warning("TomTom Geocoding request timed out")
        raise UpstreamTimeoutError("Geocoding service timed out. Please try again.") from exc
    except requests.RequestException as exc:
        logger.warning("TomTom Geocoding network error: %s", redact_secrets(str(exc), cfg.api_key))
        raise ExternalServiceError("Unable to reach the geocoding service.") from exc

    if response.status_code != 200:
        logger.warning("TomTom Geocoding returned HTTP %s", response.status_code)
        _raise_for_upstream_status(response.status_code, "Geocoding service")

    try:
        payload = response.json()
    except ValueError as exc:
        raise UnexpectedUpstreamResponseError(
            "Geocoding service returned invalid JSON."
        ) from exc

    results = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(results, list):
        raise UnexpectedUpstreamResponseError(
            "Geocoding service returned an unexpected response structure."
        )

    normalized: list[dict[str, Any]] = []
    for item in results:
        if not isinstance(item, dict):
            continue
        address = item.get("address") or {}
        position = item.get("position") or {}
        if not isinstance(position, dict) or not isinstance(address, dict):
            continue
        lat = position.get("lat")
        lon = position.get("lon")
        if not (type(lat) in (int, float) and -90 <= lat <= 90 and
                type(lon) in (int, float) and -180 <= lon <= 180):
            continue

        formatted_address = (
            address.get("freeformAddress")
            or ", ".join(
                part
                for part in (
                    address.get("municipality"),
                    address.get("countrySubdivision"),
                    address.get("country"),
                )
                if part
            )
            or query
        )
        region = address.get("countrySubdivisionName") or address.get("countrySubdivision")
        normalized.append(
            {
                "formatted_address": formatted_address,
                "latitude": float(lat),
                "longitude": float(lon),
                "country": address.get("country") or address.get("countryCode") or "United States",
                "region": region if region else None,
            }
        )

    return normalized
