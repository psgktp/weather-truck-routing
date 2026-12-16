"""Open-Meteo Weather Forecast service with batching, caching, and unit normalization."""

from __future__ import annotations

import logging
import math
import threading
import time
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from typing import Any

import requests
from django.conf import settings

from routing_api.exceptions import (
    ExternalServiceError,
    UnexpectedUpstreamResponseError,
    UpstreamRateLimitError,
    UpstreamTimeoutError,
)

from routing_api.services.quota import reserve_upstream_quota

logger = logging.getLogger(__name__)

OPEN_METEO_BASE_URL = "https://api.open-meteo.com/v1/forecast"
HOURLY_VARIABLES = ("wind_speed_10m", "rain", "showers", "snowfall")
MAX_COORDS_PER_BATCH = 40
MAX_FORECAST_DAYS = 16
CACHE_MAX_ENTRIES = 256
CACHE_TTL_SECONDS = 900  # 15 minutes
MAX_RETRIES = 2

_CACHE_LOCK = threading.Lock()
_FORECAST_CACHE: OrderedDict[tuple[float, float, int], tuple[float, dict[str, Any]]] = OrderedDict()


def clear_weather_cache() -> None:
    """Clear the bounded weather cache (useful for deterministic testing)."""
    with _CACHE_LOCK:
        _FORECAST_CACHE.clear()


def _coord_key(lat: float, lon: float) -> tuple[float, float]:
    return (round(float(lat), 3), round(float(lon), 3))


def _convert_wind_to_mph(value: float, unit: str) -> float:
    u = (unit or "").strip().lower()
    if u in ("mp/h", "mph"):
        return float(value)
    if u in ("km/h", "kmh", "kph"):
        return float(value) * 0.621371192
    if u in ("m/s", "ms"):
        return float(value) * 2.23693629
    if u in ("kn", "kt", "kts", "knots"):
        return float(value) * 1.15077945
    raise UnexpectedUpstreamResponseError(f"Unsupported wind speed unit from weather provider: '{unit}'.")


def _convert_precip_to_inches(value: float, unit: str) -> float:
    u = (unit or "").strip().lower()
    if u in ("inch", "in", "inches"):
        return float(value)
    if u == "mm":
        return float(value) / 25.4
    if u == "cm":
        return float(value) / 2.54
    raise UnexpectedUpstreamResponseError(f"Unsupported precipitation unit from weather provider: '{unit}'.")


def _parse_utc_timestamp(ts: str) -> datetime:
    cleaned = ts.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _normalize_location_forecast(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize a single Open-Meteo location payload into UTC-indexed hourly mph / in/hr series."""
    if not isinstance(raw, dict):
        raise UnexpectedUpstreamResponseError("Weather provider returned an invalid location.")
    hourly = raw.get("hourly")
    units = raw.get("hourly_units")
    if not isinstance(hourly, dict) or not isinstance(units, dict):
        raise UnexpectedUpstreamResponseError(
            "Weather provider response is missing 'hourly' or 'hourly_units'."
        )

    times = hourly.get("time")
    if not isinstance(times, list) or not times:
        raise UnexpectedUpstreamResponseError("Weather provider returned empty hourly timestamps.")

    wind_unit = units.get("wind_speed_10m", "km/h")
    rain_unit = units.get("rain", "mm")
    showers_unit = units.get("showers", "mm")
    snow_unit = units.get("snowfall", "cm")

    wind_series = hourly.get("wind_speed_10m") or []
    rain_series = hourly.get("rain") or []
    showers_series = hourly.get("showers") or []
    snow_series = hourly.get("snowfall") or []

    by_hour: dict[str, dict[str, float | None]] = {}
    ordered_hours: list[str] = []

    for idx, ts_str in enumerate(times):
        try:
            dt_utc = _parse_utc_timestamp(str(ts_str))
        except (ValueError, OverflowError) as exc:
            raise UnexpectedUpstreamResponseError("Weather provider returned an invalid hourly timestamp.") from exc
        hour_key = dt_utc.isoformat()

        w_raw = wind_series[idx] if idx < len(wind_series) else None
        r_raw = rain_series[idx] if idx < len(rain_series) else None
        sh_raw = showers_series[idx] if idx < len(showers_series) else None
        sn_raw = snow_series[idx] if idx < len(snow_series) else None

        wind_mph = _convert_wind_to_mph(w_raw, wind_unit) if type(w_raw) in (int, float) and 0 <= w_raw < math.inf else None
        rain_in = _convert_precip_to_inches(r_raw, rain_unit) if type(r_raw) in (int, float) and 0 <= r_raw < math.inf else None
        showers_in = (
            _convert_precip_to_inches(sh_raw, showers_unit) if type(sh_raw) in (int, float) and 0 <= sh_raw < math.inf else None
        )
        snow_in = _convert_precip_to_inches(sn_raw, snow_unit) if type(sn_raw) in (int, float) and 0 <= sn_raw < math.inf else None

        # Combine stratiform rain and convective showers without double counting;
        # never treat missing values as zero.
        if rain_in is not None and showers_in is not None:
            total_rain_in: float | None = rain_in + showers_in
        else:
            total_rain_in = None

        by_hour[hour_key] = {
            "wind_speed_mph": wind_mph,
            "rain_in_hr": total_rain_in,
            "rain_component_in_hr": rain_in,
            "showers_component_in_hr": showers_in,
            "snowfall_in_hr": snow_in,
        }
        ordered_hours.append(hour_key)

    return {
        "latitude": raw.get("latitude"),
        "longitude": raw.get("longitude"),
        "hours": ordered_hours,
        "by_hour": by_hour,
    }


def _request_open_meteo_batch(
    coords: list[tuple[float, float]],
    forecast_days: int,
) -> list[dict[str, Any]]:
    """Fetch a batch of coordinates from Open-Meteo with timeout and limited retries."""
    timeout = int(getattr(settings, "EXTERNAL_API_TIMEOUT_SECONDS", 25))
    params = {
        "latitude": ",".join(str(lat) for lat, _ in coords),
        "longitude": ",".join(str(lon) for _, lon in coords),
        "hourly": ",".join(HOURLY_VARIABLES),
        "forecast_days": forecast_days,
        "timezone": "UTC",
    }

    last_exc: Exception | None = None
    # Budget one unit per location through day 14, and two above that.
    quota_cost = len(coords) * math.ceil(forecast_days / 14)
    for attempt in range(MAX_RETRIES + 1):
        reserve_upstream_quota("open-meteo", quota_cost)
        try:
            response = requests.get(
                OPEN_METEO_BASE_URL,
                params=params,
                timeout=timeout,
                verify=True,
                allow_redirects=False,
                headers={"Accept": "application/json"},
            )
        except requests.Timeout as exc:
            last_exc = exc
            if attempt < MAX_RETRIES:
                time.sleep(0.3 * (attempt + 1))
                continue
            raise UpstreamTimeoutError("Weather service timed out. Please try again.") from exc
        except requests.RequestException as exc:
            last_exc = exc
            if attempt < MAX_RETRIES:
                time.sleep(0.3 * (attempt + 1))
                continue
            raise ExternalServiceError("Unable to reach the weather service.") from exc

        if response.status_code == 200:
            try:
                payload = response.json()
            except ValueError as exc:
                raise UnexpectedUpstreamResponseError(
                    "Weather service returned invalid JSON."
                ) from exc

            # Open-Meteo returns a dict for 1 coordinate and a list for multiple coordinates
            if isinstance(payload, dict) and len(coords) == 1:
                return [payload]
            if isinstance(payload, list) and len(payload) == len(coords):
                return payload
            raise UnexpectedUpstreamResponseError(
                "Weather service returned an unexpected batch response structure."
            )

        if response.status_code == 429:
            raise UpstreamRateLimitError(
                "Weather service rate limit exceeded. Please try again shortly."
            )
        if response.status_code >= 500 and attempt < MAX_RETRIES:
            time.sleep(0.3 * (attempt + 1))
            continue
        if response.status_code >= 500:
            raise ExternalServiceError(
                f"Weather service is temporarily unavailable (upstream {response.status_code})."
            )
        raise ExternalServiceError(
            f"Weather service returned an unexpected status ({response.status_code})."
        )

    raise ExternalServiceError("Weather service request failed.") from last_exc


def fetch_hourly_forecasts(
    coordinates: list[tuple[float, float]],
    forecast_days: int = 3,
) -> tuple[dict[tuple[float, float], dict[str, Any]], int]:
    """Fetch and cache normalized hourly forecasts for unique coordinates.

    Returns (forecasts_by_coord_key, api_calls_made).
    Designed for reuse by both checkpoint risk evaluation and the 0-48h heatmap.
    """
    clamped_days = max(1, min(MAX_FORECAST_DAYS, int(forecast_days)))
    unique_keys: list[tuple[float, float]] = []
    seen: set[tuple[float, float]] = set()
    for lat, lon in coordinates:
        key = _coord_key(lat, lon)
        if key not in seen:
            seen.add(key)
            unique_keys.append(key)

    results: dict[tuple[float, float], dict[str, Any]] = {}
    missing_keys: list[tuple[float, float]] = []
    now_mono = time.monotonic()

    with _CACHE_LOCK:
        for key in unique_keys:
            cache_key = (key[0], key[1], clamped_days)
            cached = _FORECAST_CACHE.get(cache_key)
            if cached is not None and (now_mono - cached[0]) < CACHE_TTL_SECONDS:
                _FORECAST_CACHE.move_to_end(cache_key)
                results[key] = cached[1]
            else:
                missing_keys.append(key)

    api_calls = 0
    for start in range(0, len(missing_keys), MAX_COORDS_PER_BATCH):
        batch = missing_keys[start : start + MAX_COORDS_PER_BATCH]
        raw_batch = _request_open_meteo_batch(batch, clamped_days)
        api_calls += 1

        now_mono = time.monotonic()
        with _CACHE_LOCK:
            for coord, raw_loc in zip(batch, raw_batch):
                normalized = _normalize_location_forecast(raw_loc)
                results[coord] = normalized
                cache_key = (coord[0], coord[1], clamped_days)
                _FORECAST_CACHE[cache_key] = (now_mono, normalized)
                _FORECAST_CACHE.move_to_end(cache_key)
                while len(_FORECAST_CACHE) > CACHE_MAX_ENTRIES:
                    _FORECAST_CACHE.popitem(last=False)

    return results, api_calls


def _ceil_hour_utc(dt_utc: datetime) -> datetime:
    """Return the UTC hour ending the preceding-hour precipitation period covering dt_utc."""
    dt_utc = dt_utc.astimezone(timezone.utc)
    base = dt_utc.replace(minute=0, second=0, microsecond=0)
    if dt_utc.minute > 0 or dt_utc.second > 0 or dt_utc.microsecond > 0:
        return base + timedelta(hours=1)
    return base


def _nearest_hour_utc(dt_utc: datetime) -> datetime:
    """Return the nearest UTC hour for instantaneous wind speed."""
    dt_utc = dt_utc.astimezone(timezone.utc)
    base = dt_utc.replace(minute=0, second=0, microsecond=0)
    if dt_utc.minute >= 30:
        return base + timedelta(hours=1)
    return base


def attach_weather_to_checkpoints(
    routes_with_checkpoints: list[tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]],
) -> dict[str, Any]:
    """Batch-fetch Open-Meteo forecasts for all route checkpoints and attach matched weather."""
    all_coords: list[tuple[float, float]] = []
    max_eta_utc: datetime | None = None
    now_utc = datetime.now(timezone.utc)

    for _, checkpoints, _ in routes_with_checkpoints:
        for cp in checkpoints:
            all_coords.append((cp["latitude"], cp["longitude"]))
            eta_utc = cp["_eta_utc"]
            if max_eta_utc is None or eta_utc > max_eta_utc:
                max_eta_utc = eta_utc

    if max_eta_utc is None:
        forecast_days = 3
    else:
        delta_days = math.ceil(max(0.0, (max_eta_utc - now_utc).total_seconds()) / 86400.0) + 1
        forecast_days = max(3, min(MAX_FORECAST_DAYS, delta_days))

    forecasts, api_calls = fetch_hourly_forecasts(all_coords, forecast_days=forecast_days)

    for _, checkpoints, _ in routes_with_checkpoints:
        for cp in checkpoints:
            eta_utc: datetime = cp["_eta_utc"]
            key = _coord_key(cp["latitude"], cp["longitude"])
            forecast = forecasts.get(key) or {}
            by_hour = forecast.get("by_hour") or {}

            precip_hour_key = _ceil_hour_utc(eta_utc).isoformat()
            wind_hour_key = _nearest_hour_utc(eta_utc).isoformat()

            precip_entry = by_hour.get(precip_hour_key)
            wind_entry = by_hour.get(wind_hour_key)

            wind_mph = wind_entry.get("wind_speed_mph") if wind_entry else None
            rain_in_hr = precip_entry.get("rain_in_hr") if precip_entry else None
            snow_in_hr = precip_entry.get("snowfall_in_hr") if precip_entry else None

            missing_fields: list[str] = []
            if wind_mph is None:
                missing_fields.append("wind_speed_mph")
            if rain_in_hr is None:
                missing_fields.append("rain_in_hr")
            if snow_in_hr is None:
                missing_fields.append("snowfall_in_hr")

            cp["weather"] = {
                "available": len(missing_fields) == 0,
                "matched_wind_hour_utc": wind_hour_key if wind_entry else None,
                "matched_precip_hour_utc": precip_hour_key if precip_entry else None,
                "wind_speed_mph": wind_mph,
                "rain_in_hr": rain_in_hr,
                "snowfall_in_hr": snow_in_hr,
                "missing_fields": missing_fields,
            }

    return {
        "unique_coordinates_queried": len({ _coord_key(lat, lon) for lat, lon in all_coords }),
        "weather_api_calls": api_calls,
        "forecast_days_requested": forecast_days,
    }
