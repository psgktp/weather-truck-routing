"""Standalone API validation script for Phase 1B.

Validates:
- TomTom Geocoding API (Search v2)
- TomTom Routing API (Calculate Route v1, truck mode + alternatives + progress)
- Open-Meteo Weather Forecast API (multi-coordinate hourly forecast >= 48h)
- OpenFreeMap MapLibre GL JS style endpoint

Uses Python standard library only so no global packages are required.
"""

from __future__ import annotations

import gzip
import http.client
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REQUEST_TIMEOUT_SECONDS = 25
PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = PROJECT_ROOT / ".env"

SAMPLE_ADDRESSES = [
    "Chicago, IL",
    "Dallas, TX",
]
FALLBACK_COORDS = [
    (41.8781, -87.6298),  # Chicago, IL
    (32.7767, -96.7970),  # Dallas, TX
]
OPEN_METEO_COORDS = [
    (41.8781, -87.6298),  # Chicago, IL
    (38.6270, -90.1994),  # St. Louis, MO
    (32.7767, -96.7970),  # Dallas, TX
]
OPENFREEMAP_STYLE_URL = "https://tiles.openfreemap.org/styles/liberty"


@dataclass
class ValidationResult:
    api_name: str
    status: str  # PASS | FAIL | SKIPPED
    http_status: str
    response_time_ms: str
    data_availability: str
    details: str


def load_env_file(env_path: Path) -> dict[str, str]:
    """Parse key=value pairs from a .env file without external dependencies."""
    values: dict[str, str] = {}
    if not env_path.is_file():
        return values
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key:
            values[key] = val
    return values


def get_tomtom_api_key() -> str:
    """Return TOMTOM_API_KEY from environment or .env, or empty string if unset."""
    env_values = load_env_file(ENV_PATH)
    key = os.environ.get("TOMTOM_API_KEY", "").strip() or env_values.get("TOMTOM_API_KEY", "").strip()
    if key.lower() in {"", "your_tomtom_api_key_here", "changeme", "placeholder"}:
        return ""
    return key


def sanitize_text(text: str, secret: str = "") -> str:
    """Redact API keys and sensitive query parameters from logs and error messages."""
    sanitized = re.sub(r"(key=)[^&\s\"']+", r"\1***REDACTED***", text, flags=re.IGNORECASE)
    if secret:
        sanitized = sanitized.replace(secret, "***REDACTED***")
    return sanitized


def build_ssl_context() -> ssl.SSLContext:
    """Create a verified SSL context, using certifi CA bundle if available."""
    try:
        import certifi  # type: ignore

        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def http_get_json(url: str, secret: str = "") -> tuple[int, float, Any]:
    """Perform an HTTP GET request and return (status_code, elapsed_ms, parsed_json)."""
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "Accept-Encoding": "gzip",
            "User-Agent": "SpotterAI-WeatherTruckRouting-Validator/1.0",
        },
        method="GET",
    )
    ssl_ctx = build_ssl_context()
    start = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_SECONDS, context=ssl_ctx) as resp:
            raw_bytes = resp.read()
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            if resp.headers.get("Content-Encoding", "").lower() == "gzip":
                raw_bytes = gzip.decompress(raw_bytes)
            body = raw_bytes.decode("utf-8")
            return resp.status, elapsed_ms, json.loads(body)
    except urllib.error.HTTPError as exc:
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        err_body = ""
        try:
            err_bytes = exc.read()
            if exc.headers and exc.headers.get("Content-Encoding", "").lower() == "gzip":
                err_bytes = gzip.decompress(err_bytes)
            err_body = err_bytes.decode("utf-8", errors="replace")[:300]
        except Exception:
            pass
        msg = sanitize_text(f"HTTP {exc.code} {exc.reason}: {err_body}".strip(), secret)
        raise RuntimeError(f"{exc.code}|{elapsed_ms:.1f}|{msg}") from exc
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        reason = getattr(exc, "reason", str(exc))
        msg = sanitize_text(f"Network/HTTP error: {reason}", secret)
        raise RuntimeError(f"ERR|{elapsed_ms:.1f}|{msg}") from exc
    except json.JSONDecodeError as exc:
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        msg = sanitize_text(f"Invalid JSON response: {exc.msg}", secret)
        raise RuntimeError(f"200|{elapsed_ms:.1f}|{msg}") from exc


def parse_runtime_error(exc: RuntimeError) -> tuple[str, str, str]:
    """Extract (http_status, elapsed_ms, message) from formatted RuntimeError."""
    parts = str(exc).split("|", 2)
    if len(parts) == 3:
        return parts[0], parts[1], parts[2]
    return "ERR", "-", str(exc)


def validate_tomtom_geocoding(api_key: str) -> tuple[ValidationResult, list[tuple[float, float]]]:
    """Validate TomTom Search v2 Geocoding API with two sample US city addresses."""
    api_name = "TomTom Geocoding API"
    if not api_key:
        return (
            ValidationResult(
                api_name=api_name,
                status="SKIPPED",
                http_status="-",
                response_time_ms="-",
                data_availability="Not tested",
                details="TOMTOM_API_KEY is missing. Add it to .env and re-run.",
            ),
            [],
        )

    coords: list[tuple[float, float]] = []
    statuses: list[int] = []
    total_ms = 0.0

    try:
        for address in SAMPLE_ADDRESSES:
            encoded_addr = urllib.parse.quote(address)
            params = urllib.parse.urlencode(
                {"key": api_key, "limit": 1, "countrySet": "US"}
            )
            url = f"https://api.tomtom.com/search/2/geocode/{encoded_addr}.json?{params}"
            status, elapsed_ms, payload = http_get_json(url, secret=api_key)
            statuses.append(status)
            total_ms += elapsed_ms

            results = payload.get("results")
            if not isinstance(results, list) or not results:
                return (
                    ValidationResult(
                        api_name=api_name,
                        status="FAIL",
                        http_status=str(status),
                        response_time_ms=f"{total_ms:.1f} ms",
                        data_availability="Missing results",
                        details=f"No geocoding results returned for '{address}'.",
                    ),
                    [],
                )

            pos = results[0].get("position", {})
            lat, lon = pos.get("lat"), pos.get("lon")
            if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
                return (
                    ValidationResult(
                        api_name=api_name,
                        status="FAIL",
                        http_status=str(status),
                        response_time_ms=f"{total_ms:.1f} ms",
                        data_availability="Missing coordinates",
                        details=f"Invalid position structure for '{address}'.",
                    ),
                    [],
                )
            coords.append((float(lat), float(lon)))

        coord_summary = "; ".join(
            f"{addr} -> ({lat:.4f}, {lon:.4f})"
            for addr, (lat, lon) in zip(SAMPLE_ADDRESSES, coords)
        )
        return (
            ValidationResult(
                api_name=api_name,
                status="PASS",
                http_status=", ".join(str(s) for s in statuses),
                response_time_ms=f"{total_ms:.1f} ms",
                data_availability="2/2 US addresses geocoded",
                details=coord_summary,
            ),
            coords,
        )
    except RuntimeError as exc:
        http_status, elapsed_ms, msg = parse_runtime_error(exc)
        return (
            ValidationResult(
                api_name=api_name,
                status="FAIL",
                http_status=http_status,
                response_time_ms=f"{elapsed_ms} ms" if elapsed_ms != "-" else "-",
                data_availability="Unavailable",
                details=sanitize_text(msg, api_key),
            ),
            [],
        )


def validate_tomtom_routing(
    api_key: str, coords: list[tuple[float, float]]
) -> ValidationResult:
    """Validate TomTom Routing API for truck mode, alternatives, geometry, and progress."""
    api_name = "TomTom Routing API"
    if not api_key:
        return ValidationResult(
            api_name=api_name,
            status="SKIPPED",
            http_status="-",
            response_time_ms="-",
            data_availability="Not tested",
            details="TOMTOM_API_KEY is missing. Add it to .env and re-run.",
        )

    origin, dest = coords[:2] if len(coords) >= 2 else FALLBACK_COORDS
    locations = f"{origin[0]},{origin[1]}:{dest[0]},{dest[1]}"
    params = urllib.parse.urlencode(
        {
            "key": api_key,
            "travelMode": "truck",
            "maxAlternatives": 2,
            "routeRepresentation": "polyline",
            "instructionsType": "text",
            "computeTravelTimeFor": "all",
            "vehicleWidth": 2.55,
            "vehicleHeight": 4.0,
            "vehicleWeight": 36000,
        }
    )
    url = f"https://api.tomtom.com/routing/1/calculateRoute/{locations}/json?{params}"

    try:
        status, elapsed_ms, payload = http_get_json(url, secret=api_key)
        routes = payload.get("routes")
        if not isinstance(routes, list) or not routes:
            return ValidationResult(
                api_name=api_name,
                status="FAIL",
                http_status=str(status),
                response_time_ms=f"{elapsed_ms:.1f} ms",
                data_availability="No routes returned",
                details="Response missing 'routes' array.",
            )

        route_count = len(routes)
        primary = routes[0]
        summary = primary.get("summary", {})
        length_m = summary.get("lengthInMeters")
        duration_s = summary.get("travelTimeInSeconds")
        legs = primary.get("legs", [])
        points = legs[0].get("points", []) if legs and isinstance(legs, list) else []
        instructions = primary.get("guidance", {}).get("instructions", [])

        has_progress = (
            isinstance(instructions, list)
            and len(instructions) > 0
            and all(
                "routeOffsetInMeters" in item and "travelTimeInSeconds" in item
                for item in instructions[:5]
            )
        )

        missing_parts: list[str] = []
        if not isinstance(length_m, (int, float)) or length_m <= 0:
            missing_parts.append("lengthInMeters")
        if not isinstance(duration_s, (int, float)) or duration_s <= 0:
            missing_parts.append("travelTimeInSeconds")
        if not isinstance(points, list) or len(points) == 0:
            missing_parts.append("route geometry points")
        if not has_progress:
            missing_parts.append("cumulative routeOffsetInMeters/travelTimeInSeconds")

        if missing_parts:
            return ValidationResult(
                api_name=api_name,
                status="FAIL",
                http_status=str(status),
                response_time_ms=f"{elapsed_ms:.1f} ms",
                data_availability=f"Missing: {', '.join(missing_parts)}",
                details=f"Returned {route_count} route(s), but required fields are incomplete.",
            )

        alt_note = (
            f"Returned {route_count} genuine routes (1 primary + {route_count - 1} alternatives)."
            if route_count >= 3
            else f"WARNING: Returned fewer than 3 genuine routes ({route_count} total)."
        )
        km = length_m / 1000.0
        hrs = duration_s / 3600.0
        availability = (
            f"{route_count} route(s); {len(points)} pts; "
            f"{len(instructions)} progress checkpoints"
        )
        return ValidationResult(
            api_name=api_name,
            status="PASS",
            http_status=str(status),
            response_time_ms=f"{elapsed_ms:.1f} ms",
            data_availability=availability,
            details=f"{alt_note} Primary: {km:.1f} km, {hrs:.1f} hrs.",
        )
    except RuntimeError as exc:
        http_status, elapsed_ms, msg = parse_runtime_error(exc)
        return ValidationResult(
            api_name=api_name,
            status="FAIL",
            http_status=http_status,
            response_time_ms=f"{elapsed_ms} ms" if elapsed_ms != "-" else "-",
            data_availability="Unavailable",
            details=sanitize_text(msg, api_key),
        )


def validate_open_meteo() -> ValidationResult:
    """Validate Open-Meteo hourly forecast for multiple coordinates (>= 48h)."""
    api_name = "Open-Meteo Weather API"
    lats = ",".join(str(lat) for lat, _ in OPEN_METEO_COORDS)
    lons = ",".join(str(lon) for _, lon in OPEN_METEO_COORDS)
    params = urllib.parse.urlencode(
        {
            "latitude": lats,
            "longitude": lons,
            "hourly": "wind_speed_10m,rain,showers,snowfall",
            "forecast_days": 3,
            "timezone": "UTC",
        }
    )
    url = f"https://api.open-meteo.com/v1/forecast?{params}"

    try:
        status, elapsed_ms, payload = http_get_json(url)
        if not isinstance(payload, list) or len(payload) != len(OPEN_METEO_COORDS):
            return ValidationResult(
                api_name=api_name,
                status="FAIL",
                http_status=str(status),
                response_time_ms=f"{elapsed_ms:.1f} ms",
                data_availability="Coordinate batch mismatch",
                details=f"Expected {len(OPEN_METEO_COORDS)} location entries, got {type(payload).__name__}.",
            )

        required_vars = ("wind_speed_10m", "rain", "showers", "snowfall")
        min_hours = None
        units_summary = ""

        for idx, loc in enumerate(payload):
            hourly = loc.get("hourly", {})
            units = loc.get("hourly_units", {})
            times = hourly.get("time", [])
            if not isinstance(times, list) or len(times) < 48:
                return ValidationResult(
                    api_name=api_name,
                    status="FAIL",
                    http_status=str(status),
                    response_time_ms=f"{elapsed_ms:.1f} ms",
                    data_availability=f"Location {idx} < 48h",
                    details=f"Expected >= 48 hourly timestamps, got {len(times)}.",
                )
            for var in required_vars:
                series = hourly.get(var)
                if not isinstance(series, list) or len(series) != len(times) or var not in units:
                    return ValidationResult(
                        api_name=api_name,
                        status="FAIL",
                        http_status=str(status),
                        response_time_ms=f"{elapsed_ms:.1f} ms",
                        data_availability=f"Missing {var}",
                        details=f"Location {idx} missing hourly series or unit for '{var}'.",
                    )
            min_hours = len(times) if min_hours is None else min(min_hours, len(times))
            if idx == 0:
                units_summary = ", ".join(f"{k}={units[k]}" for k in ("time", *required_vars))

        first_ts = payload[0]["hourly"]["time"][0]
        last_ts = payload[0]["hourly"]["time"][-1]
        return ValidationResult(
            api_name=api_name,
            status="PASS",
            http_status=str(status),
            response_time_ms=f"{elapsed_ms:.1f} ms",
            data_availability=f"{len(payload)} coords, {min_hours}h forecast",
            details=f"Range: {first_ts} to {last_ts}. Units: {units_summary}.",
        )
    except RuntimeError as exc:
        http_status, elapsed_ms, msg = parse_runtime_error(exc)
        return ValidationResult(
            api_name=api_name,
            status="FAIL",
            http_status=http_status,
            response_time_ms=f"{elapsed_ms} ms" if elapsed_ms != "-" else "-",
            data_availability="Unavailable",
            details=msg,
        )


def validate_openfreemap() -> ValidationResult:
    """Validate OpenFreeMap MapLibre GL JS style JSON endpoint."""
    api_name = "OpenFreeMap Style API"
    try:
        status, elapsed_ms, payload = http_get_json(OPENFREEMAP_STYLE_URL)
        has_version = isinstance(payload, dict) and "version" in payload
        has_sources = isinstance(payload, dict) and isinstance(payload.get("sources"), dict)
        has_layers = isinstance(payload, dict) and isinstance(payload.get("layers"), list)

        if not (has_version and has_sources and has_layers):
            return ValidationResult(
                api_name=api_name,
                status="FAIL",
                http_status=str(status),
                response_time_ms=f"{elapsed_ms:.1f} ms",
                data_availability="Invalid style JSON",
                details="Style JSON missing 'version', 'sources', or 'layers'.",
            )

        layer_count = len(payload["layers"])
        source_names = ", ".join(payload["sources"].keys())
        return ValidationResult(
            api_name=api_name,
            status="PASS",
            http_status=str(status),
            response_time_ms=f"{elapsed_ms:.1f} ms",
            data_availability=f"Style v{payload['version']}, {layer_count} layers",
            details=f"Endpoint: {OPENFREEMAP_STYLE_URL} (sources: {source_names}).",
        )
    except RuntimeError as exc:
        http_status, elapsed_ms, msg = parse_runtime_error(exc)
        return ValidationResult(
            api_name=api_name,
            status="FAIL",
            http_status=http_status,
            response_time_ms=f"{elapsed_ms} ms" if elapsed_ms != "-" else "-",
            data_availability="Unavailable",
            details=msg,
        )


def print_report(results: list[ValidationResult]) -> None:
    """Print a clean, sanitized validation summary report."""
    print("\n=== Phase 1B API Validation Report ===")
    headers = ("API Name", "Status", "HTTP", "Time", "Data Availability", "Details")
    rows = [
        (
            r.api_name,
            r.status,
            r.http_status,
            r.response_time_ms,
            r.data_availability,
            r.details,
        )
        for r in results
    ]

    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))

    fmt = " | ".join(f"{{:<{w}}}" for w in widths)
    sep = "-+-".join("-" * w for w in widths)
    print(fmt.format(*headers))
    print(sep)
    for row in rows:
        print(fmt.format(*row))

    counts = {
        "PASS": sum(1 for r in results if r.status == "PASS"),
        "FAIL": sum(1 for r in results if r.status == "FAIL"),
        "SKIPPED": sum(1 for r in results if r.status == "SKIPPED"),
    }
    print(
        f"\nSummary: {counts['PASS']} PASS, {counts['FAIL']} FAIL, {counts['SKIPPED']} SKIPPED"
    )


def main() -> int:
    api_key = get_tomtom_api_key()
    geo_result, coords = validate_tomtom_geocoding(api_key)
    route_result = validate_tomtom_routing(api_key, coords)
    weather_result = validate_open_meteo()
    map_result = validate_openfreemap()

    results = [geo_result, route_result, weather_result, map_result]
    print_report(results)

    return 1 if any(r.status == "FAIL" for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
