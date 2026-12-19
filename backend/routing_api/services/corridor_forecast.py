"""Corridor weather sampling and 0-48 hour forecast grid service."""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any

from routing_api.exceptions import ExternalServiceError
from routing_api.services.visual_crossing import VISUAL_CROSSING_PROVIDER
from routing_api.services.weather import (
    MAX_FORECAST_DAYS,
    PRIMARY_PROVIDER,
    _ceil_hour_utc,
    _nearest_hour_utc,
    fetch_hourly_forecasts_with_stats,
)

MAX_CORRIDOR_SAMPLES = 40
FORECAST_HOURS_COUNT = 49  # Hours 0..48 inclusive
MILES_PER_DEG_LAT = 69.0


def _subsample_polyline(coords: list[list[float]], max_vertices: int = 80) -> list[tuple[float, float]]:
    """Return evenly spaced (lat, lon) samples along a [lon, lat] polyline."""
    n = len(coords)
    if n <= max_vertices:
        return [(float(lat), float(lon)) for lon, lat in coords]
    step = (n - 1) / float(max_vertices - 1)
    sampled: list[tuple[float, float]] = []
    for i in range(max_vertices):
        idx = min(n - 1, int(round(i * step)))
        lon, lat = coords[idx]
        sampled.append((float(lat), float(lon)))
    return sampled


def _point_to_segment_distance_miles(
    plat: float,
    plon: float,
    alat: float,
    alon: float,
    blat: float,
    blon: float,
    cos_lat: float,
) -> float:
    """Approximate planar distance in miles from point P to segment AB."""
    px = plon * cos_lat * MILES_PER_DEG_LAT
    py = plat * MILES_PER_DEG_LAT
    ax = alon * cos_lat * MILES_PER_DEG_LAT
    ay = alat * MILES_PER_DEG_LAT
    bx = blon * cos_lat * MILES_PER_DEG_LAT
    by = blat * MILES_PER_DEG_LAT

    dx = bx - ax
    dy = by - ay
    seg_len_sq = dx * dx + dy * dy
    if seg_len_sq <= 1e-12:
        return math.hypot(px - ax, py - ay)

    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg_len_sq))
    proj_x = ax + t * dx
    proj_y = ay + t * dy
    return math.hypot(px - proj_x, py - proj_y)


def _min_distance_to_routes_miles(
    lat: float,
    lon: float,
    route_polylines: list[list[tuple[float, float]]],
    cos_lat: float,
) -> float:
    best = float("inf")
    for poly in route_polylines:
        for i in range(len(poly) - 1):
            alat, alon = poly[i]
            blat, blon = poly[i + 1]
            d = _point_to_segment_distance_miles(lat, lon, alat, alon, blat, blon, cos_lat)
            if d < best:
                best = d
    return best


def generate_corridor_grid(
    routes: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Generate a regular, deduplicated grid of sampling cells covering all route corridors.

    Avoids querying empty corners of a full rectangular bounding box and adapts cell
    resolution so total samples never exceed MAX_CORRIDOR_SAMPLES.
    """
    polylines: list[list[tuple[float, float]]] = []
    all_lats: list[float] = []
    all_lons: list[float] = []

    for route in routes:
        coords = route.get("coordinates") or []
        sub = _subsample_polyline(coords, max_vertices=80)
        if len(sub) >= 2:
            polylines.append(sub)
            for lat, lon in sub:
                all_lats.append(lat)
                all_lons.append(lon)

    if not polylines:
        raise ValueError("At least one route with >= 2 coordinates is required.")

    min_lat, max_lat = min(all_lats), max(all_lats)
    min_lon, max_lon = min(all_lons), max(all_lons)
    mid_lat = (min_lat + max_lat) / 2.0
    cos_lat = max(0.2, math.cos(math.radians(mid_lat)))

    lat_span_mi = (max_lat - min_lat) * MILES_PER_DEG_LAT
    lon_span_mi = (max_lon - min_lon) * MILES_PER_DEG_LAT * cos_lat
    diag_miles = math.hypot(lat_span_mi, lon_span_mi)

    # Choose initial grid resolution based on corridor span
    if diag_miles <= 120.0:
        cell_lat_deg = 0.20
    elif diag_miles <= 400.0:
        cell_lat_deg = 0.30
    elif diag_miles <= 1000.0:
        cell_lat_deg = 0.50
    else:
        cell_lat_deg = 0.75

    buffer_miles = max(16.0, cell_lat_deg * MILES_PER_DEG_LAT * 0.95)
    cells: list[tuple[float, float]] = []

    for _ in range(25):
        cell_lon_deg = round(cell_lat_deg / cos_lat, 4)
        buffer_miles = max(14.0, cell_lat_deg * MILES_PER_DEG_LAT * 0.9)
        pad_lat = buffer_miles / MILES_PER_DEG_LAT
        pad_lon = buffer_miles / (MILES_PER_DEG_LAT * cos_lat)

        i_min = math.floor((min_lat - pad_lat) / cell_lat_deg)
        i_max = math.ceil((max_lat + pad_lat) / cell_lat_deg)
        j_min = math.floor((min_lon - pad_lon) / cell_lon_deg)
        j_max = math.ceil((max_lon + pad_lon) / cell_lon_deg)

        if (i_max - i_min + 1) * (j_max - j_min + 1) > 4000:
            cell_lat_deg = round(cell_lat_deg * 1.25, 3)
            continue

        candidate_cells: list[tuple[float, float]] = []
        for i in range(i_min, i_max + 1):
            c_lat = round((i + 0.5) * cell_lat_deg, 4)
            if c_lat < -89.9 or c_lat > 89.9:
                continue
            for j in range(j_min, j_max + 1):
                c_lon = round((j + 0.5) * cell_lon_deg, 4)
                if c_lon < -180.0 or c_lon > 180.0:
                    continue
                dist_mi = _min_distance_to_routes_miles(c_lat, c_lon, polylines, cos_lat)
                if dist_mi <= buffer_miles:
                    candidate_cells.append((c_lat, c_lon))
                    if len(candidate_cells) > MAX_CORRIDOR_SAMPLES:
                        break
            if len(candidate_cells) > MAX_CORRIDOR_SAMPLES:
                break

        if 1 <= len(candidate_cells) <= MAX_CORRIDOR_SAMPLES:
            cells = candidate_cells
            break

        if len(candidate_cells) > MAX_CORRIDOR_SAMPLES:
            cell_lat_deg = round(cell_lat_deg * 1.25, 3)
        else:
            # Fallback if corridor was ultra-tiny: ensure at least midpoint cell
            cells = [(round(mid_lat, 4), round((min_lon + max_lon) / 2.0, 4))]
            break

    if not cells:
        cells = [(round(mid_lat, 4), round((min_lon + max_lon) / 2.0, 4))]
        cell_lon_deg = round(cell_lat_deg / cos_lat, 4)

    cell_objs = [
        {
            "cell_id": f"cell-{idx + 1}",
            "latitude": lat,
            "longitude": lon,
        }
        for idx, (lat, lon) in enumerate(cells)
    ]

    sampling_meta = {
        "strategy": "corridor_grid",
        "cell_lat_deg": round(cell_lat_deg, 4),
        "cell_lon_deg": round(cell_lat_deg / cos_lat, 4),
        "approx_resolution_miles": round(cell_lat_deg * MILES_PER_DEG_LAT, 1),
        "corridor_buffer_miles": round(buffer_miles, 1),
        "sample_count": len(cell_objs),
        "max_sample_count": MAX_CORRIDOR_SAMPLES,
        "bounds": [
            round(min(c["longitude"] for c in cell_objs) - (cell_lat_deg / cos_lat) / 2.0, 4),
            round(min(c["latitude"] for c in cell_objs) - cell_lat_deg / 2.0, 4),
            round(max(c["longitude"] for c in cell_objs) + (cell_lat_deg / cos_lat) / 2.0, 4),
            round(max(c["latitude"] for c in cell_objs) + cell_lat_deg / 2.0, 4),
        ],
    }
    return cell_objs, sampling_meta


def build_corridor_forecast(
    routes: list[dict[str, Any]],
    reference_dt: datetime,
) -> dict[str, Any]:
    """Fetch 0-48h hourly Open-Meteo forecasts for corridor grid cells."""
    reference_utc = reference_dt.astimezone(timezone.utc)
    now_utc = datetime.now(timezone.utc)
    end_utc = reference_utc + timedelta(hours=FORECAST_HOURS_COUNT - 1)

    delta_days = math.ceil(max(0.0, (end_utc - now_utc).total_seconds()) / 86400.0) + 1
    forecast_days = max(3, min(MAX_FORECAST_DAYS, delta_days))

    cells, sampling_meta = generate_corridor_grid(routes)
    coords = [(c["latitude"], c["longitude"]) for c in cells]

    forecasts_by_coord, stats = fetch_hourly_forecasts_with_stats(
        coords, forecast_days=forecast_days
    )
    api_calls = stats["weather_api_calls"]

    frame_datetimes = [
        reference_utc + timedelta(hours=h) for h in range(FORECAST_HOURS_COUNT)
    ]
    timestamps = [dt.isoformat() for dt in frame_datetimes]

    wind_avail = 0
    rain_avail = 0
    snow_avail = 0
    frame_available_counts = [0] * FORECAST_HOURS_COUNT

    populated_cells: list[dict[str, Any]] = []
    for cell in cells:
        coord_key = (round(cell["latitude"], 3), round(cell["longitude"], 3))
        forecast = forecasts_by_coord.get(coord_key) or {}
        by_hour = forecast.get("by_hour") or {}
        cell_source = forecast.get("provider") or PRIMARY_PROVIDER if forecast else None

        wind_arr: list[float | None] = []
        rain_arr: list[float | None] = []
        snow_arr: list[float | None] = []

        for h_idx, frame_dt in enumerate(frame_datetimes):
            wind_hour_key = _nearest_hour_utc(frame_dt).isoformat()
            precip_hour_key = _ceil_hour_utc(frame_dt).isoformat()

            wind_entry = by_hour.get(wind_hour_key) or {}
            precip_entry = by_hour.get(precip_hour_key) or {}

            w_val = wind_entry.get("wind_speed_mph")
            r_val = precip_entry.get("rain_in_hr")
            s_val = precip_entry.get("snowfall_in_hr")

            wind_arr.append(w_val if isinstance(w_val, (int, float)) else None)
            rain_arr.append(r_val if isinstance(r_val, (int, float)) else None)
            snow_arr.append(s_val if isinstance(s_val, (int, float)) else None)

            if wind_arr[-1] is not None:
                wind_avail += 1
            if rain_arr[-1] is not None:
                rain_avail += 1
            if snow_arr[-1] is not None:
                snow_avail += 1
            if (
                wind_arr[-1] is not None
                and rain_arr[-1] is not None
                and snow_arr[-1] is not None
            ):
                frame_available_counts[h_idx] += 1

        populated_cells.append(
            {
                "cell_id": cell["cell_id"],
                "latitude": cell["latitude"],
                "longitude": cell["longitude"],
                "source": cell_source,
                "wind": wind_arr,
                "rain": rain_arr,
                "snow": snow_arr,
            }
        )

    total_slots = len(populated_cells) * FORECAST_HOURS_COUNT
    complete = (
        total_slots > 0
        and wind_avail == total_slots
        and rain_avail == total_slots
        and snow_avail == total_slots
    )

    warnings: list[str] = []
    if not complete:
        missing_frames = sum(
            1 for cnt in frame_available_counts if cnt < len(populated_cells)
        )
        warnings.append(
            f"Forecast coverage is incomplete for {missing_frames} of {FORECAST_HOURS_COUNT} hourly frames; unavailable cells are marked Unknown."
        )
    if end_utc > now_utc + timedelta(days=MAX_FORECAST_DAYS):
        warnings.append(
            f"Requested 48-hour forecast window extends beyond Open-Meteo's {MAX_FORECAST_DAYS}-day forecast horizon."
        )

    weather_sources = stats["weather_sources"]
    if weather_sources == [VISUAL_CROSSING_PROVIDER]:
        source_label = "Visual Crossing Timeline Weather API"
    elif VISUAL_CROSSING_PROVIDER in weather_sources and PRIMARY_PROVIDER in weather_sources:
        source_label = "Open-Meteo Weather Forecast API & Visual Crossing Timeline Weather API"
    else:
        source_label = "Open-Meteo Weather Forecast API"

    return {
        "reference_time": reference_utc.isoformat(),
        "timestamps": timestamps,
        "sampling": sampling_meta,
        "units": {
            "wind": "mph",
            "rain": "in/hr",
            "snow": "in/hr",
        },
        "cells": populated_cells,
        "availability": {
            "total_slots": total_slots,
            "available_wind_slots": wind_avail,
            "available_rain_slots": rain_avail,
            "available_snow_slots": snow_avail,
            "complete": complete,
            "frame_available_cells": frame_available_counts,
        },
        "source": source_label,
        "warnings": warnings,
        "metadata": {
            "weather_api_calls": api_calls,
            "open_meteo_api_calls": stats["open_meteo_api_calls"],
            "visual_crossing_api_calls": stats["visual_crossing_api_calls"],
            "weather_sources": weather_sources,
            "fallback_used": stats["fallback_used"],
            "forecast_days_requested": forecast_days,
            "cached": api_calls == 0,
        },
    }
