"""TomTom Truck Routing service."""

from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta
from typing import Any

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

METERS_PER_MILE = 1609.344
DEFAULT_TRUCK_WIDTH_METERS = 2.55
DEFAULT_TRUCK_HEIGHT_METERS = 4.0


def _format_duration(seconds: int) -> str:
    total_minutes = max(0, round(seconds / 60))
    hours, minutes = divmod(total_minutes, 60)
    if hours > 0:
        return f"{hours}h {minutes}m"
    return f"{minutes}m"


def _raise_for_upstream_status(status_code: int) -> None:
    if status_code in (401, 403):
        raise UpstreamAuthError("Routing service authentication failed.")
    if status_code == 429:
        raise UpstreamRateLimitError(
            "Routing service rate limit exceeded. Please try again shortly."
        )
    if status_code == 400:
        raise ExternalServiceError(
            "Routing service could not compute a truck route for the given locations.",
            status_code=400,
            error_code="routing_bad_request",
        )
    if status_code >= 500:
        raise ExternalServiceError(
            f"Routing service is temporarily unavailable (upstream {status_code})."
        )
    raise ExternalServiceError(
        f"Routing service returned an unexpected status ({status_code})."
    )


def calculate_truck_routes(
    origin: dict[str, Any],
    destination: dict[str, Any],
    departure_dt: datetime,
    load_weight_lbs: float,
    checkpoint_interval_miles: int,
) -> dict[str, Any]:
    """Request primary + up to 2 alternative truck routes from TomTom Routing API."""
    cfg = get_tomtom_config()

    locations = (
        f"{origin['latitude']},{origin['longitude']}:"
        f"{destination['latitude']},{destination['longitude']}"
    )
    url = f"{cfg.routing_base_url}/{locations}/json"
    params = {
        "key": cfg.api_key,
        "travelMode": "truck",
        "maxAlternatives": 2,
        "routeRepresentation": "polyline",
        "instructionsType": "text",
        "computeTravelTimeFor": "all",
        "departAt": departure_dt.isoformat(),
        "vehicleWidth": DEFAULT_TRUCK_WIDTH_METERS,
        "vehicleHeight": DEFAULT_TRUCK_HEIGHT_METERS,
    }

    reserve_upstream_quota("tomtom-routing")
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
        logger.warning("TomTom Routing request timed out")
        raise UpstreamTimeoutError("Routing service timed out. Please try again.") from exc
    except requests.RequestException as exc:
        logger.warning("TomTom Routing network error: %s", redact_secrets(str(exc), cfg.api_key))
        raise ExternalServiceError("Unable to reach the routing service.") from exc

    if response.status_code != 200:
        logger.warning("TomTom Routing returned HTTP %s", response.status_code)
        _raise_for_upstream_status(response.status_code)

    try:
        payload = response.json()
    except ValueError as exc:
        raise UnexpectedUpstreamResponseError(
            "Routing service returned invalid JSON."
        ) from exc

    raw_routes = payload.get("routes") if isinstance(payload, dict) else None
    if not isinstance(raw_routes, list) or not raw_routes:
        raise UnexpectedUpstreamResponseError(
            "Routing service returned no routes."
        )

    routes: list[dict[str, Any]] = []
    for raw_route in raw_routes[:3]:
        if not isinstance(raw_route, dict):
            continue
        summary = raw_route.get("summary")
        if not isinstance(summary, dict):
            raise UnexpectedUpstreamResponseError("Routing service returned an invalid route summary.")
        length_meters = summary.get("lengthInMeters")
        duration_seconds = summary.get("travelTimeInSeconds")
        if not all(type(value) in (int, float) and 0 < value < math.inf for value in (length_meters, duration_seconds)):
            raise UnexpectedUpstreamResponseError(
                "Routing service response is missing distance or travel duration."
            )

        legs = raw_route.get("legs") or []
        coordinates: list[list[float]] = []
        if isinstance(legs, list):
            for leg in legs:
                if not isinstance(leg, dict):
                    continue
                points = leg.get("points")
                if not isinstance(points, list):
                    continue
                for pt in points:
                    if not isinstance(pt, dict):
                        continue
                    lat = pt.get("latitude")
                    lon = pt.get("longitude")
                    if (type(lat) in (int, float) and -90 <= lat <= 90
                            and type(lon) in (int, float) and -180 <= lon <= 180):
                        coordinate = [float(lon), float(lat)]
                        if not coordinates or coordinate != coordinates[-1]:
                            coordinates.append(coordinate)

        if len(coordinates) < 2:
            raise UnexpectedUpstreamResponseError(
                "Routing service response is missing route geometry."
            )

        if any(route["geometry"]["coordinates"] == coordinates for route in routes):
            continue

        guidance = raw_route.get("guidance")
        instructions = guidance.get("instructions") if isinstance(guidance, dict) else None
        progress_points: list[dict[str, Any]] = []
        if isinstance(instructions, list):
            for instr in instructions:
                if not isinstance(instr, dict):
                    continue
                offset_m = instr.get("routeOffsetInMeters")
                elapsed_s = instr.get("travelTimeInSeconds")
                pt = instr.get("point")
                if not isinstance(pt, dict):
                    continue
                lat = pt.get("latitude")
                lon = pt.get("longitude")
                if (
                    isinstance(offset_m, (int, float))
                    and isinstance(elapsed_s, (int, float))
                    and 0 <= offset_m <= length_meters
                    and 0 <= elapsed_s <= duration_seconds
                    and type(lat) in (int, float) and -90 <= lat <= 90
                    and type(lon) in (int, float) and -180 <= lon <= 180
                ):
                    progress_points.append(
                        {
                            "distance_meters": int(round(offset_m)),
                            "distance_miles": round(offset_m / METERS_PER_MILE, 3),
                            "travel_time_seconds": int(round(elapsed_s)),
                            "latitude": float(lat),
                            "longitude": float(lon),
                        }
                    )

        arrival_time = summary.get("arrivalTime")
        if not isinstance(arrival_time, str) or not arrival_time:
            arrival_time = (
                departure_dt + timedelta(seconds=int(round(duration_seconds)))
            ).isoformat()

        routes.append(
            {
                "route_id": f"route-{len(routes) + 1}",
                "is_primary": not routes,
                "distance_miles": round(length_meters / METERS_PER_MILE, 2),
                "distance_meters": int(round(length_meters)),
                "duration_seconds": int(round(duration_seconds)),
                "duration_formatted": _format_duration(int(round(duration_seconds))),
                "departure_time": departure_dt.isoformat(),
                "estimated_arrival_time": arrival_time,
                "geometry": {
                    "type": "LineString",
                    "coordinates": coordinates,
                },
                "progress_points": progress_points,
            }
        )

    if not routes:
        raise UnexpectedUpstreamResponseError(
            "Routing service returned no valid routes."
        )

    returned_count = len(routes)
    if returned_count < 3:
        info_message = (
            f"TomTom returned {returned_count} genuine route(s) instead of 3 "
            "(1 primary + up to 2 alternatives requested)."
        )
    else:
        info_message = "Returned 3 genuine routes (1 primary and 2 alternatives)."

    return {
        "origin": origin,
        "destination": destination,
        "departure_time": departure_dt.isoformat(),
        "load_weight_lbs": load_weight_lbs,
        "checkpoint_interval_miles": checkpoint_interval_miles,
        "requested_route_count": 3,
        "returned_route_count": returned_count,
        "message": info_message,
        "routes": routes,
    }
