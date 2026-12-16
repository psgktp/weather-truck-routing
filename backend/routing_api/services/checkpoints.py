"""Checkpoint generation and ETA interpolation along route geometry."""

from __future__ import annotations

import math
from bisect import bisect_right
from datetime import datetime, timedelta, timezone
from typing import Any

METERS_PER_MILE = 1609.344
EARTH_RADIUS_METERS = 6371000.0


def _haversine_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute great-circle distance in meters between two WGS84 points."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2
    )
    return 2.0 * EARTH_RADIUS_METERS * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def _build_cumulative_geometry_distances(
    coordinates: list[list[float]], total_route_meters: float
) -> list[float]:
    """Return cumulative distance in meters for each [lon, lat] vertex, scaled to route total."""
    if not coordinates:
        return []
    raw = [0.0]
    for i in range(1, len(coordinates)):
        lon1, lat1 = coordinates[i - 1]
        lon2, lat2 = coordinates[i]
        raw.append(raw[-1] + _haversine_meters(lat1, lon1, lat2, lon2))

    raw_total = raw[-1]
    if raw_total <= 0 or total_route_meters <= 0:
        return raw
    scale = total_route_meters / raw_total
    return [d * scale for d in raw]


def _interpolate_position(
    coordinates: list[list[float]],
    cum_distances: list[float],
    target_meters: float,
) -> tuple[float, float, int, float]:
    """Interpolate (lat, lon, vertex_index, fraction) at target_meters along geometry."""
    if len(coordinates) == 1 or target_meters <= 0:
        lon, lat = coordinates[0]
        return float(lat), float(lon), 0, 0.0
    if target_meters >= cum_distances[-1]:
        lon, lat = coordinates[-1]
        return float(lat), float(lon), len(coordinates) - 1, 0.0

    idx = bisect_right(cum_distances, target_meters) - 1
    idx = max(0, min(idx, len(coordinates) - 2))
    d0 = cum_distances[idx]
    d1 = cum_distances[idx + 1]
    span = d1 - d0
    frac = (target_meters - d0) / span if span > 0 else 0.0
    frac = max(0.0, min(1.0, frac))

    lon0, lat0 = coordinates[idx]
    lon1, lat1 = coordinates[idx + 1]
    lat = lat0 + frac * (lat1 - lat0)
    lon = lon0 + frac * (lon1 - lon0)
    return float(lat), float(lon), idx, frac


def _interpolate_travel_time(
    progress_points: list[dict[str, Any]],
    target_meters: float,
    total_meters: float,
    total_duration_seconds: float,
) -> float:
    """Interpolate cumulative travel time in seconds using TomTom progress data."""
    if target_meters <= 0:
        return 0.0
    if target_meters >= total_meters:
        return float(total_duration_seconds)

    if not progress_points:
        return (target_meters / total_meters) * total_duration_seconds if total_meters > 0 else 0.0

    # Ensure monotonic progress points starting at 0 and ending at total_meters
    pts: list[tuple[float, float]] = [(0.0, 0.0)]
    for pt in progress_points:
        d = float(pt.get("distance_meters", 0.0))
        t = float(pt.get("travel_time_seconds", 0.0))
        if d >= pts[-1][0]:
            pts.append((d, max(pts[-1][1], t)))
    if pts[-1][0] < total_meters:
        pts.append((float(total_meters), max(pts[-1][1], float(total_duration_seconds))))

    distances = [p[0] for p in pts]
    idx = bisect_right(distances, target_meters) - 1
    idx = max(0, min(idx, len(pts) - 2))
    d0, t0 = pts[idx]
    d1, t1 = pts[idx + 1]
    span = d1 - d0
    frac = (target_meters - d0) / span if span > 0 else 0.0
    return t0 + frac * (t1 - t0)


def _slice_segment_coordinates(
    coordinates: list[list[float]],
    start_pos: tuple[float, float, int, float],
    end_pos: tuple[float, float, int, float],
) -> list[list[float]]:
    """Extract [lon, lat] polyline coordinates between two interpolated positions."""
    s_lat, s_lon, s_idx, _ = start_pos
    e_lat, e_lon, e_idx, e_frac = end_pos

    coords: list[list[float]] = [[round(s_lon, 6), round(s_lat, 6)]]
    last_vertex = e_idx if e_frac > 0 else e_idx - 1
    for i in range(s_idx + 1, min(last_vertex + 1, len(coordinates))):
        lon, lat = coordinates[i]
        pt = [round(float(lon), 6), round(float(lat), 6)]
        if pt != coords[-1]:
            coords.append(pt)

    end_pt = [round(e_lon, 6), round(e_lat, 6)]
    if end_pt != coords[-1]:
        coords.append(end_pt)
    if len(coords) == 1:
        coords.append(end_pt)
    return coords


def generate_route_checkpoints(
    route: dict[str, Any],
    interval_miles: int,
    departure_dt: datetime,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Generate ordered checkpoints and geometry segments for a single route.

    Returns (checkpoints, raw_segments).
    """
    coordinates = (route.get("geometry") or {}).get("coordinates") or []
    if len(coordinates) < 2:
        raise ValueError("Route geometry must contain at least 2 coordinate points.")

    total_meters = float(route.get("distance_meters") or 0.0)
    total_miles = float(route.get("distance_miles") or (total_meters / METERS_PER_MILE))
    total_duration_seconds = float(route.get("duration_seconds") or 0.0)
    progress_points = route.get("progress_points") or []

    departure_utc = departure_dt.astimezone(timezone.utc)
    cum_distances = _build_cumulative_geometry_distances(coordinates, total_meters)
    effective_total_meters = cum_distances[-1] if total_meters <= 0 else total_meters

    interval_meters = float(interval_miles) * METERS_PER_MILE
    target_distances_meters: list[float] = [0.0]

    step = interval_meters
    # Avoid duplicate destination checkpoint when total distance is an exact multiple
    while step < effective_total_meters - 1.0:
        target_distances_meters.append(step)
        step += interval_meters
    if effective_total_meters > 0:
        target_distances_meters.append(effective_total_meters)

    checkpoints: list[dict[str, Any]] = []
    positions: list[tuple[float, float, int, float]] = []

    for idx, target_m in enumerate(target_distances_meters):
        pos = _interpolate_position(coordinates, cum_distances, target_m)
        positions.append(pos)
        lat, lon, _, _ = pos

        elapsed_s = _interpolate_travel_time(
            progress_points=progress_points,
            target_meters=target_m,
            total_meters=effective_total_meters,
            total_duration_seconds=total_duration_seconds,
        )
        eta_utc = departure_utc + timedelta(seconds=elapsed_s)

        if idx == len(target_distances_meters) - 1:
            dist_miles = round(total_miles, 2)
        else:
            dist_miles = round(target_m / METERS_PER_MILE, 2)

        prev_miles = checkpoints[-1]["distance_from_origin_miles"] if checkpoints else 0.0
        segment_miles = round(max(0.0, dist_miles - prev_miles), 2) if idx > 0 else 0.0

        checkpoints.append(
            {
                "checkpoint_id": f"{route['route_id']}-cp-{idx + 1}",
                "latitude": round(lat, 6),
                "longitude": round(lon, 6),
                "distance_from_origin_miles": dist_miles,
                "estimated_arrival_time": eta_utc.isoformat(),
                "segment_distance_miles": segment_miles,
                "_eta_utc": eta_utc,
            }
        )

    raw_segments: list[dict[str, Any]] = []
    for idx in range(len(checkpoints) - 1):
        seg_coords = _slice_segment_coordinates(
            coordinates, positions[idx], positions[idx + 1]
        )
        seg_dist = round(
            max(
                0.0,
                checkpoints[idx + 1]["distance_from_origin_miles"]
                - checkpoints[idx]["distance_from_origin_miles"],
            ),
            2,
        )
        raw_segments.append(
            {
                "segment_index": idx,
                "start_checkpoint_id": checkpoints[idx]["checkpoint_id"],
                "end_checkpoint_id": checkpoints[idx + 1]["checkpoint_id"],
                "distance_miles": seg_dist,
                "_distance_miles": (target_distances_meters[idx + 1] - target_distances_meters[idx]) / METERS_PER_MILE,
                "geometry": {
                    "type": "LineString",
                    "coordinates": seg_coords,
                },
            }
        )

    return checkpoints, raw_segments
