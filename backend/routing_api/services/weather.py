"""Open-Meteo Weather Forecast service with batching, caching, and unit normalization."""

from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
from collections import OrderedDict
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlsplit

import requests
from django.conf import settings

from routing_api.exceptions import (
    ExternalServiceError,
    QuotaExceededError,
    UnexpectedUpstreamResponseError,
    UpstreamRateLimitError,
    UpstreamTimeoutError,
)
from routing_api.services.config import is_visual_crossing_configured
from routing_api.services.quota import reserve_upstream_quota
from routing_api.services.visual_crossing import (
    MAX_FORECAST_DAYS as VC_MAX_FORECAST_DAYS,
    VISUAL_CROSSING_PROVIDER,
    fetch_visual_crossing_forecasts,
)

logger = logging.getLogger(__name__)

PRIMARY_PROVIDER = "Open-Meteo"
OPEN_METEO_BASE_URL = "https://api.open-meteo.com/v1/forecast"
HOURLY_VARIABLES = ("wind_speed_10m", "rain", "showers", "snowfall")
MAX_COORDS_PER_BATCH = 40
MAX_FORECAST_DAYS = 16
CACHE_MAX_ENTRIES = 256
CACHE_TTL_SECONDS = 900  # 15 minutes
MAX_RETRIES = 2
MAX_RETRY_AFTER_SECONDS = 86400
REDIS_FORECAST_KEY_PREFIX = "weather-truck-routing:forecast"
REDIS_COOLDOWN_KEY_PREFIX = "weather-truck-routing:cooldown"


def _cooldown_redis_key(provider: str = "open-meteo") -> str:
    scope = (os.environ.get("RENDER_SERVICE_ID", "") or "default").strip()
    return f"{REDIS_COOLDOWN_KEY_PREFIX}:{provider}:{scope}"

_CACHE_LOCK = threading.Lock()
_FORECAST_CACHE: OrderedDict[tuple[float, float], tuple[float, int, dict[str, Any]]] = OrderedDict()
_PROVIDER_COOLDOWN_UNTIL: dict[str, float] = {"open-meteo": 0.0, "visual-crossing": 0.0}


def clear_weather_cache() -> None:
    """Clear the bounded weather cache and upstream cooldowns (useful for testing)."""
    with _CACHE_LOCK:
        _FORECAST_CACHE.clear()
        for provider in _PROVIDER_COOLDOWN_UNTIL:
            _PROVIDER_COOLDOWN_UNTIL[provider] = 0.0


def _redis_cache_config() -> tuple[str, str] | None:
    """Return Upstash Redis REST config for shared caching when a real endpoint is set."""
    url = (getattr(settings, "UPSTASH_REDIS_REST_URL", "") or "").strip().rstrip("/")
    token = (getattr(settings, "UPSTASH_REDIS_REST_TOKEN", "") or "").strip()
    if not (url and token):
        return None
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.hostname.endswith(".invalid"):
        return None
    return url, token


def _redis_pipeline(commands: list[list[Any]]) -> list[Any] | None:
    """Execute a fail-open Upstash Redis REST pipeline for cache/cooldown sharing."""
    cfg = _redis_cache_config()
    if cfg is None or not commands:
        return None
    url, token = cfg
    try:
        response = requests.post(
            f"{url}/pipeline",
            json=commands,
            headers={"Authorization": f"Bearer {token}"},
            timeout=2,
            allow_redirects=False,
        )
        if response.status_code != 200:
            return None
        payload = response.json()
        if not isinstance(payload, list) or len(payload) != len(commands):
            return None
        return [
            item.get("result") if isinstance(item, dict) and "error" not in item else None
            for item in payload
        ]
    except (requests.RequestException, ValueError, TypeError):
        return None


def _forecast_redis_key(coord: tuple[float, float]) -> str:
    return f"{REDIS_FORECAST_KEY_PREFIX}:{coord[0]}:{coord[1]}"


def _parse_retry_after_seconds(response: Any, now_epoch: float) -> tuple[int | None, dict[str, str]]:
    """Extract Retry-After or X-RateLimit-Reset seconds and safe diagnostic headers."""
    raw_headers = getattr(response, "headers", None)
    if not isinstance(raw_headers, Mapping):
        return None, {}

    lowered: dict[str, str] = {}
    for k, v in raw_headers.items():
        if isinstance(k, str) and isinstance(v, (str, int, float)):
            lowered[k.lower()] = str(v).strip()

    diag = {
        key: lowered[key]
        for key in ("retry-after", "x-ratelimit-limit", "x-ratelimit-remaining", "x-ratelimit-window", "x-ratelimit-reset")
        if key in lowered
    }

    retry_after: int | None = None
    ra_raw = lowered.get("retry-after")
    if ra_raw:
        try:
            retry_after = max(1, min(MAX_RETRY_AFTER_SECONDS, math.ceil(float(ra_raw))))
        except ValueError:
            try:
                dt = parsedate_to_datetime(ra_raw)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                delta = math.ceil(dt.timestamp() - now_epoch)
                if delta > 0:
                    retry_after = min(MAX_RETRY_AFTER_SECONDS, delta)
            except (ValueError, TypeError, OverflowError):
                retry_after = None

    if retry_after is None and "x-ratelimit-reset" in lowered:
        try:
            reset_epoch = float(lowered["x-ratelimit-reset"])
            delta = math.ceil(reset_epoch - now_epoch)
            if delta > 0:
                retry_after = min(MAX_RETRY_AFTER_SECONDS, delta)
            elif reset_epoch >= now_epoch - 5:
                retry_after = 1
        except (ValueError, OverflowError):
            retry_after = None

    return retry_after, diag


def _extract_rate_limit_reason(response: Any) -> str | None:
    """Safely extract Open-Meteo's JSON error reason for diagnostics."""
    try:
        payload = response.json()
    except (ValueError, TypeError):
        return None
    if isinstance(payload, dict):
        reason = payload.get("reason")
        if isinstance(reason, str) and reason.strip():
            return reason.strip()[:200]
    return None


def _get_active_cooldown_seconds(now_epoch: float, provider: str = "open-meteo") -> int | None:
    """Return remaining cooldown seconds if a provider's retry interval is active."""
    with _CACHE_LOCK:
        until = _PROVIDER_COOLDOWN_UNTIL.get(provider, 0.0)
        if until > now_epoch:
            return max(1, min(MAX_RETRY_AFTER_SECONDS, math.ceil(until - now_epoch)))

    res = _redis_pipeline([["GET", _cooldown_redis_key(provider)]])
    if res and isinstance(res[0], (str, int, float)):
        try:
            until_epoch = float(res[0])
        except (ValueError, TypeError):
            return None
        if until_epoch > now_epoch:
            with _CACHE_LOCK:
                _PROVIDER_COOLDOWN_UNTIL[provider] = max(
                    _PROVIDER_COOLDOWN_UNTIL.get(provider, 0.0), until_epoch
                )
            return max(1, min(MAX_RETRY_AFTER_SECONDS, math.ceil(until_epoch - now_epoch)))
    return None


def _record_provider_cooldown(provider: str, retry_after: int | None, now_epoch: float) -> None:
    """Persist a provider's retry interval locally and across workers when provided."""
    if retry_after is None or retry_after <= 0:
        return
    until_epoch = now_epoch + retry_after
    with _CACHE_LOCK:
        _PROVIDER_COOLDOWN_UNTIL[provider] = max(
            _PROVIDER_COOLDOWN_UNTIL.get(provider, 0.0), until_epoch
        )
    _redis_pipeline([["SET", _cooldown_redis_key(provider), f"{until_epoch:.3f}", "EX", retry_after]])


def _record_open_meteo_cooldown(retry_after: int | None, now_epoch: float) -> None:
    _record_provider_cooldown("open-meteo", retry_after, now_epoch)


def _rate_limit_message(retry_after: int | None) -> str:
    if retry_after is not None:
        return f"Weather service rate limit exceeded. Please try again in {retry_after}s."
    return "Weather service rate limit exceeded. Please try again shortly."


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
        "provider": PRIMARY_PROVIDER,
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
            now_epoch = time.time()
            retry_after, diag = _parse_retry_after_seconds(response, now_epoch)
            reason = _extract_rate_limit_reason(response)
            logger.warning(
                "Open-Meteo returned HTTP 429 (retry_after=%s, limit=%s, remaining=%s, window=%s, reset=%s, reason=%s)",
                retry_after,
                diag.get("x-ratelimit-limit"),
                diag.get("x-ratelimit-remaining"),
                diag.get("x-ratelimit-window"),
                diag.get("x-ratelimit-reset"),
                reason,
            )
            _record_open_meteo_cooldown(retry_after, now_epoch)
            raise UpstreamRateLimitError(_rate_limit_message(retry_after), retry_after=retry_after)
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


def _store_forecast_entries(
    entries: dict[tuple[float, float], dict[str, Any]],
    cached_days: int,
    now_epoch: float,
) -> None:
    """Store normalized forecasts in the bounded local LRU cache and shared Redis."""
    if not entries:
        return
    redis_writes: list[list[Any]] = []
    with _CACHE_LOCK:
        for coord, normalized in entries.items():
            _FORECAST_CACHE[coord] = (now_epoch, cached_days, normalized)
            _FORECAST_CACHE.move_to_end(coord)
            while len(_FORECAST_CACHE) > CACHE_MAX_ENTRIES:
                _FORECAST_CACHE.popitem(last=False)
            redis_writes.append([
                "SET",
                _forecast_redis_key(coord),
                json.dumps({"fetched_at": now_epoch, "days": cached_days, "data": normalized}),
                "EX",
                CACHE_TTL_SECONDS,
            ])
    _redis_pipeline(redis_writes)


def fetch_hourly_forecasts_with_stats(
    coordinates: list[tuple[float, float]],
    forecast_days: int = 3,
) -> tuple[dict[tuple[float, float], dict[str, Any]], dict[str, Any]]:
    """Fetch and cache normalized hourly forecasts with automatic Visual Crossing failover."""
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
    now_epoch = time.time()

    with _CACHE_LOCK:
        for key in unique_keys:
            cached = _FORECAST_CACHE.get(key)
            if (
                cached is not None
                and (now_epoch - cached[0]) < CACHE_TTL_SECONDS
                and cached[1] >= clamped_days
            ):
                _FORECAST_CACHE.move_to_end(key)
                results[key] = cached[2]
            else:
                missing_keys.append(key)

    # Check shared Redis cache for cross-worker reuse before hitting upstream APIs.
    if missing_keys:
        redis_results = _redis_pipeline([["GET", _forecast_redis_key(k)] for k in missing_keys])
        if redis_results is not None:
            still_missing: list[tuple[float, float]] = []
            with _CACHE_LOCK:
                for key, raw_entry in zip(missing_keys, redis_results):
                    loaded: dict[str, Any] | None = None
                    if isinstance(raw_entry, str):
                        try:
                            parsed = json.loads(raw_entry)
                            fetched_at = parsed.get("fetched_at")
                            cached_days = parsed.get("days")
                            data = parsed.get("data")
                            if (
                                isinstance(fetched_at, (int, float))
                                and isinstance(cached_days, int)
                                and isinstance(data, dict)
                                and (now_epoch - fetched_at) < CACHE_TTL_SECONDS
                                and cached_days >= clamped_days
                            ):
                                loaded = data
                                _FORECAST_CACHE[key] = (float(fetched_at), cached_days, data)
                                _FORECAST_CACHE.move_to_end(key)
                                while len(_FORECAST_CACHE) > CACHE_MAX_ENTRIES:
                                    _FORECAST_CACHE.popitem(last=False)
                        except (ValueError, TypeError, AttributeError):
                            loaded = None
                    if loaded is not None:
                        results[key] = loaded
                    else:
                        still_missing.append(key)
            missing_keys = still_missing

    om_calls = 0
    vc_calls = 0
    remaining_keys = list(missing_keys)
    primary_error: Exception | None = None

    if remaining_keys:
        cooldown = _get_active_cooldown_seconds(now_epoch, "open-meteo")
        if cooldown is not None:
            primary_error = UpstreamRateLimitError(_rate_limit_message(cooldown), retry_after=cooldown)
        else:
            for start in range(0, len(missing_keys), MAX_COORDS_PER_BATCH):
                batch = missing_keys[start : start + MAX_COORDS_PER_BATCH]
                try:
                    raw_batch = _request_open_meteo_batch(batch, clamped_days)
                    om_calls += 1
                    batch_entries = {
                        coord: _normalize_location_forecast(raw_loc)
                        for coord, raw_loc in zip(batch, raw_batch)
                    }
                    results.update(batch_entries)
                    _store_forecast_entries(batch_entries, clamped_days, time.time())
                    remaining_keys = missing_keys[start + len(batch) :]
                except QuotaExceededError:
                    raise
                except (UpstreamRateLimitError, UpstreamTimeoutError, ExternalServiceError) as exc:
                    primary_error = exc
                    logger.warning(
                        "Open-Meteo unavailable (%s); checking Visual Crossing fallback for %d location(s).",
                        exc.error_code,
                        len(remaining_keys),
                    )
                    break

    if remaining_keys and primary_error is not None:
        if not is_visual_crossing_configured():
            raise primary_error

        vc_cooldown = _get_active_cooldown_seconds(time.time(), "visual-crossing")
        if vc_cooldown is not None:
            raise UpstreamRateLimitError(
                f"Both Open-Meteo and Visual Crossing weather services are temporarily rate-limited. Please try again in {vc_cooldown}s.",
                retry_after=vc_cooldown,
            )

        try:
            vc_entries, vc_calls = fetch_visual_crossing_forecasts(remaining_keys)
            results.update(vc_entries)
            _store_forecast_entries(vc_entries, min(VC_MAX_FORECAST_DAYS, clamped_days), time.time())
        except QuotaExceededError as vc_exc:
            raise UpstreamRateLimitError(
                "Primary weather service is unavailable and fallback weather quota is exhausted. Try again later.",
                retry_after=vc_exc.retry_after,
            ) from vc_exc
        except UpstreamRateLimitError as vc_exc:
            _record_provider_cooldown("visual-crossing", vc_exc.retry_after, time.time())
            retry_after = vc_exc.retry_after or getattr(primary_error, "retry_after", None)
            raise UpstreamRateLimitError(
                (
                    f"Both Open-Meteo and Visual Crossing weather services are rate-limited. Please try again in {retry_after}s."
                    if retry_after is not None
                    else "Both Open-Meteo and Visual Crossing weather services are temporarily rate-limited. Please try again shortly."
                ),
                retry_after=retry_after,
            ) from vc_exc
        except (UpstreamTimeoutError, ExternalServiceError) as vc_exc:
            if isinstance(primary_error, UpstreamRateLimitError):
                raise UpstreamRateLimitError(
                    "Open-Meteo is rate-limited and fallback weather service Visual Crossing is temporarily unavailable. Please try again shortly.",
                    retry_after=primary_error.retry_after,
                ) from vc_exc
            raise ExternalServiceError(
                "Both Open-Meteo and Visual Crossing weather services are temporarily unavailable. Please try again shortly.",
                status_code=vc_exc.status_code,
                error_code=vc_exc.error_code,
            ) from vc_exc

    sources: list[str] = []
    for key in unique_keys:
        entry = results.get(key)
        if entry:
            prov = entry.get("provider") or PRIMARY_PROVIDER
            if prov not in sources:
                sources.append(prov)

    stats = {
        "weather_api_calls": om_calls + vc_calls,
        "open_meteo_api_calls": om_calls,
        "visual_crossing_api_calls": vc_calls,
        "weather_sources": sources,
        "fallback_used": VISUAL_CROSSING_PROVIDER in sources,
    }
    return results, stats


def fetch_hourly_forecasts(
    coordinates: list[tuple[float, float]],
    forecast_days: int = 3,
) -> tuple[dict[tuple[float, float], dict[str, Any]], int]:
    """Fetch and cache normalized hourly forecasts for unique coordinates.

    Returns (forecasts_by_coord_key, api_calls_made).
    Designed for reuse by both checkpoint risk evaluation and the 0-48h heatmap.
    """
    results, stats = fetch_hourly_forecasts_with_stats(coordinates, forecast_days=forecast_days)
    return results, stats["weather_api_calls"]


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

    forecasts, stats = fetch_hourly_forecasts_with_stats(all_coords, forecast_days=forecast_days)

    for _, checkpoints, _ in routes_with_checkpoints:
        for cp in checkpoints:
            eta_utc: datetime = cp["_eta_utc"]
            key = _coord_key(cp["latitude"], cp["longitude"])
            forecast = forecasts.get(key) or {}
            by_hour = forecast.get("by_hour") or {}
            provider = forecast.get("provider") or PRIMARY_PROVIDER if forecast else None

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
                "source": provider,
                "matched_wind_hour_utc": wind_hour_key if wind_entry else None,
                "matched_precip_hour_utc": precip_hour_key if precip_entry else None,
                "wind_speed_mph": wind_mph,
                "rain_in_hr": rain_in_hr,
                "snowfall_in_hr": snow_in_hr,
                "missing_fields": missing_fields,
            }

    return {
        "unique_coordinates_queried": len({ _coord_key(lat, lon) for lat, lon in all_coords }),
        "weather_api_calls": stats["weather_api_calls"],
        "open_meteo_api_calls": stats["open_meteo_api_calls"],
        "visual_crossing_api_calls": stats["visual_crossing_api_calls"],
        "weather_sources": stats["weather_sources"],
        "fallback_used": stats["fallback_used"],
        "forecast_days_requested": forecast_days,
    }
