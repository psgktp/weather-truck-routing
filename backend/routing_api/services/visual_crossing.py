"""Visual Crossing Timeline Weather API fallback adapter."""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

import requests

from routing_api.exceptions import (
    ExternalServiceError,
    UnexpectedUpstreamResponseError,
    UpstreamAuthError,
    UpstreamRateLimitError,
    UpstreamTimeoutError,
)
from routing_api.services.config import get_visual_crossing_config, redact_secrets
from routing_api.services.quota import reserve_upstream_quota

logger = logging.getLogger(__name__)

VISUAL_CROSSING_PROVIDER = "Visual Crossing"
REQUIRED_ELEMENTS = ("datetimeEpoch", "windspeed", "precip", "preciptype", "snow")
MAX_FORECAST_DAYS = 15
MAX_CONCURRENCY = 2
MAX_RETRIES = 1
MAX_RETRY_AFTER_SECONDS = 86400

_LIQUID_PRECIP_TYPES = frozenset({"rain", "freezingrain"})
_FROZEN_PRECIP_TYPES = frozenset({"snow", "ice", "sleet"})


def _is_valid_non_negative_number(value: Any) -> bool:
    return type(value) in (int, float) and 0 <= value < math.inf


def _parse_retry_after_seconds(response: Any, now_epoch: float) -> int | None:
    """Safely parse Retry-After header from Visual Crossing 429 responses."""
    raw_headers = getattr(response, "headers", None)
    if not isinstance(raw_headers, Mapping):
        return None
    for k, v in raw_headers.items():
        if isinstance(k, str) and k.lower() == "retry-after" and isinstance(v, (str, int, float)):
            ra_raw = str(v).strip()
            try:
                return max(1, min(MAX_RETRY_AFTER_SECONDS, math.ceil(float(ra_raw))))
            except ValueError:
                try:
                    dt = parsedate_to_datetime(ra_raw)
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    delta = math.ceil(dt.timestamp() - now_epoch)
                    if delta > 0:
                        return min(MAX_RETRY_AFTER_SECONDS, delta)
                except (ValueError, TypeError, OverflowError):
                    return None
    return None


def _derive_rain_inches(precip_raw: Any, ptype_raw: Any) -> float | None:
    """Determine liquid rainfall rate without misclassifying snow or mixed precipitation.

    Under unitGroup=us, Visual Crossing reports total liquid-equivalent precip (in)
    and snow accumulation (in). When snow/ice co-occurs with rain or preciptype is
    unavailable for non-zero precip, liquid rain cannot be isolated reliably -> None.
    """
    if not _is_valid_non_negative_number(precip_raw):
        return None

    precip_val = float(precip_raw)
    if precip_val == 0.0:
        return 0.0

    if not isinstance(ptype_raw, list):
        return None

    ptype_set = {
        str(item).strip().lower()
        for item in ptype_raw
        if isinstance(item, str) and item.strip()
    }
    if not ptype_set:
        return None

    has_liquid = bool(ptype_set & _LIQUID_PRECIP_TYPES)
    has_frozen = bool(ptype_set & _FROZEN_PRECIP_TYPES)

    if not has_liquid and has_frozen:
        return 0.0
    if has_liquid and not has_frozen:
        return precip_val
    return None


def normalize_visual_crossing_forecast(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize a Visual Crossing Timeline JSON response into UTC-indexed mph / in/hr series."""
    if not isinstance(raw, dict):
        raise UnexpectedUpstreamResponseError("Fallback weather provider returned an invalid payload.")

    days = raw.get("days")
    if not isinstance(days, list) or not days:
        raise UnexpectedUpstreamResponseError("Fallback weather provider returned empty forecast days.")

    by_hour: dict[str, dict[str, float | None]] = {}
    ordered_hours: list[str] = []

    for day in days:
        if not isinstance(day, dict):
            continue
        hours = day.get("hours")
        if not isinstance(hours, list):
            continue
        for hour in hours:
            if not isinstance(hour, dict):
                continue
            epoch = hour.get("datetimeEpoch")
            if type(epoch) not in (int, float) or not math.isfinite(epoch):
                raise UnexpectedUpstreamResponseError(
                    "Fallback weather provider returned an invalid hourly epoch timestamp."
                )
            dt_utc = datetime.fromtimestamp(int(round(epoch)), tz=timezone.utc)
            hour_key = dt_utc.isoformat()

            w_raw = hour.get("windspeed")
            sn_raw = hour.get("snow")
            wind_mph = float(w_raw) if _is_valid_non_negative_number(w_raw) else None
            snow_in = float(sn_raw) if _is_valid_non_negative_number(sn_raw) else None
            rain_in = _derive_rain_inches(hour.get("precip"), hour.get("preciptype"))

            by_hour[hour_key] = {
                "wind_speed_mph": wind_mph,
                "rain_in_hr": rain_in,
                "snowfall_in_hr": snow_in,
            }
            ordered_hours.append(hour_key)

    if not ordered_hours:
        raise UnexpectedUpstreamResponseError("Fallback weather provider returned empty hourly data.")

    return {
        "latitude": raw.get("latitude"),
        "longitude": raw.get("longitude"),
        "provider": VISUAL_CROSSING_PROVIDER,
        "hours": ordered_hours,
        "by_hour": by_hour,
    }


def _request_visual_crossing_location(
    coord: tuple[float, float],
    api_key: str,
    base_url: str,
    timeout_seconds: int,
) -> tuple[dict[str, Any], int]:
    """Fetch and normalize hourly 15-day forecast for one coordinate from Visual Crossing."""
    lat, lon = coord
    url = f"{base_url}/{lat},{lon}"
    params = {
        "unitGroup": "us",
        "include": "hours",
        "elements": ",".join(REQUIRED_ELEMENTS),
        "contentType": "json",
        "key": api_key,
    }

    last_exc: Exception | None = None
    attempts = 0
    for attempt in range(MAX_RETRIES + 1):
        reserve_upstream_quota("visual-crossing", 1)
        attempts += 1
        try:
            response = requests.get(
                url,
                params=params,
                timeout=timeout_seconds,
                verify=True,
                allow_redirects=False,
                headers={"Accept": "application/json"},
            )
        except requests.Timeout as exc:
            last_exc = exc
            if attempt < MAX_RETRIES:
                time.sleep(0.3 * (attempt + 1))
                continue
            raise UpstreamTimeoutError("Fallback weather service timed out. Please try again.") from exc
        except requests.RequestException as exc:
            last_exc = exc
            logger.warning(
                "Visual Crossing network error: %s",
                redact_secrets(str(exc), api_key),
            )
            if attempt < MAX_RETRIES:
                time.sleep(0.3 * (attempt + 1))
                continue
            raise ExternalServiceError("Unable to reach the fallback weather service.") from exc

        if response.status_code == 200:
            try:
                payload = response.json()
            except ValueError as exc:
                raise UnexpectedUpstreamResponseError(
                    "Fallback weather service returned invalid JSON."
                ) from exc
            return normalize_visual_crossing_forecast(payload), attempts

        if response.status_code in (401, 403):
            logger.warning("Visual Crossing returned HTTP %s", response.status_code)
            raise UpstreamAuthError("Fallback weather service authentication failed.")

        if response.status_code == 429:
            retry_after = _parse_retry_after_seconds(response, time.time())
            logger.warning(
                "Visual Crossing returned HTTP 429 (retry_after=%s)",
                retry_after,
            )
            msg = (
                f"Fallback weather service rate limit exceeded. Please try again in {retry_after}s."
                if retry_after is not None
                else "Fallback weather service rate limit exceeded. Please try again shortly."
            )
            raise UpstreamRateLimitError(msg, retry_after=retry_after)

        if response.status_code >= 500 and attempt < MAX_RETRIES:
            time.sleep(0.3 * (attempt + 1))
            continue

        if response.status_code >= 500:
            raise ExternalServiceError(
                f"Fallback weather service is temporarily unavailable (upstream {response.status_code})."
            )
        raise ExternalServiceError(
            f"Fallback weather service returned an unexpected status ({response.status_code})."
        )

    raise ExternalServiceError("Fallback weather service request failed.") from last_exc


def fetch_visual_crossing_forecasts(
    coords: list[tuple[float, float]],
) -> tuple[dict[tuple[float, float], dict[str, Any]], int]:
    """Fetch normalized hourly forecasts for unique coordinates with bounded concurrency."""
    if not coords:
        return {}, 0

    cfg = get_visual_crossing_config()
    results: dict[tuple[float, float], dict[str, Any]] = {}
    total_calls = 0

    worker_count = max(1, min(MAX_CONCURRENCY, len(coords)))
    if worker_count == 1:
        for coord in coords:
            normalized, calls = _request_visual_crossing_location(
                coord, cfg.api_key, cfg.base_url, cfg.timeout_seconds
            )
            results[coord] = normalized
            total_calls += calls
        return results, total_calls

    with ThreadPoolExecutor(max_workers=worker_count) as executor:
        future_map = {
            executor.submit(
                _request_visual_crossing_location,
                coord,
                cfg.api_key,
                cfg.base_url,
                cfg.timeout_seconds,
            ): coord
            for coord in coords
        }
        try:
            for future in as_completed(future_map):
                coord = future_map[future]
                normalized, calls = future.result()
                results[coord] = normalized
                total_calls += calls
        except Exception:
            for pending in future_map:
                pending.cancel()
            raise

    return results, total_calls
