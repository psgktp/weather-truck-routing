# Weather-Aware Truck Routing

A full-stack commercial fleet decision-support application built as a technical recruitment assessment demonstration (Spotter AI Full Stack Developer assessment) that evaluates alternative truck routes against time-interpolated weather forecasts, cargo-dependent wind thresholds, and a 0–48-hour corridor weather heatmap.

> **Hosted Application:** https://weather-truck-routing-4fdk.onrender.com
> **Backend API:** https://weather-truck-routing-backend-us.onrender.com
> *(Note: Hosted on Render's free tier; initial requests after inactivity may take ~30–60s due to cold start.)*

---

## Table of Contents

1. [Project Overview](#1-project-overview)
2. [Core Features](#2-core-features)
3. [Technology Stack](#3-technology-stack)
4. [System Architecture](#4-system-architecture)
5. [Risk Calculation](#5-risk-calculation)
6. [Route Recommendation](#6-route-recommendation)
7. [API Documentation](#7-api-documentation)
8. [Local Installation and Execution](#8-local-installation-and-execution)
9. [Environment Variables](#9-environment-variables)
10. [Testing and Verification](#10-testing-and-verification)
11. [Performance and Reliability](#11-performance-and-reliability)
12. [Assumptions and Limitations](#12-assumptions-and-limitations)
13. [Deployment](#13-deployment)
14. [Data Sources and Attribution](#14-data-sources-and-attribution)

---

## 1. Project Overview

Long-haul and regional freight dispatches face weather hazards—such as crosswinds on high-profile trailers, heavy rain, and winter snowfall—that vary along a route over the duration of a trip. Comparing routes solely by distance or static weather misses when and where a truck will encounter severe conditions, especially as cargo load affects wind stability.

**Weather-Aware Truck Routing** solves this by:
- Generating truck-specific primary and alternative routes for a planned departure time and timezone.
- Sampling road geometry at regular mileage intervals (`10`, `25`, or `50` miles) and calculating each checkpoint's UTC arrival time from cumulative route progress.
- Matching each checkpoint ETA to hourly weather forecasts, evaluating weather and cargo-load risk rules, and ranking eligible routes deterministically.
- Providing an interactive 0–48-hour corridor weather heatmap so dispatchers can inspect wind, rain, and snowfall across the entire trip corridor over time.

---

## 2. Core Features

- **Alternative Truck Routes:** Queries TomTom Truck Routing (`travelMode=truck`, `maxAlternatives=2`) for up to three genuine routes, deduplicates identical geometries, and reports actual returned route counts without fabricating routes.
- **ETA-Based Weather Sampling:** Interpolates checkpoint ETAs along cumulative road geometry using TomTom progress data and queries batched Open-Meteo hourly forecasts (`wind_speed_10m`, `rain`, `showers`, `snowfall`).
- **Configurable Checkpoints:** Supports `10`, `25` (default), and `50`-mile intervals, always including origin, destination, and any final partial-distance segment.
- **Weather & Load-Dependent Risk Engine:** Classifies every checkpoint across `Low`, `Moderate`, `High`, `Severe`, `No Travel`, and `Unknown` using wind, rain, snow, and strict cargo-weight wind escalation rules (`> 30,000 lb` and `> 40,000 lb`).
- **Deterministic Route Recommendation:** Evaluates segment-level mileage aggregations and ranks eligible routes lexicographically (`Severe` miles → `High` miles → distance-weighted average risk → travel duration), excluding `No Travel` and incomplete-coverage routes.
- **Interactive Map:** Renders color-coded route segments, clickable checkpoints, Origin/Destination markers, and bidirectional card-to-map selection using MapLibre GL JS and the OpenFreeMap Liberty basemap.
- **Corridor Weather Heatmap & 0–48h Forecast Slider:** Samples a corridor-masked regular grid (up to `40` cells) across all returned routes for 49 hourly frames (`+0h` to `+48h`), supporting local client-side scrubbing across **Wind (mph)**, **Rain (in/hr)**, and **Snow (in/hr)** overlays.

---

## 3. Technology Stack

| Layer | Technologies |
| :--- | :--- |
| **Frontend** | React 19, Vite 8, Tailwind CSS v4, MapLibre GL JS 6, Lucide React |
| **Basemap & Tiles** | OpenFreeMap (`https://tiles.openfreemap.org/styles/liberty`) |
| **Backend** | Python 3.13, Django 5.2 LTS, Django REST Framework, `django-cors-headers`, `requests`, `python-dotenv`, Gunicorn (Linux production) |
| **External APIs** | TomTom Search v2 (Geocoding), TomTom Routing v1 (Truck Routing), Open-Meteo Weather Forecast API (Primary), Visual Crossing Timeline Weather API (Fallback) |
| **Shared Quota Store** | Upstash Redis REST API (atomic Lua fixed-window rate/quota reservation) |
| **Testing** | Django `SimpleTestCase` + `unittest.mock` + `fakeredis`, Vitest + React Testing Library + `jsdom` |

---

## 4. System Architecture

```mermaid
flowchart LR
    User["Dispatcher Browser\nReact + Vite + MapLibre GL JS"]
    Tiles["OpenFreeMap CDN\nVector Tiles & Liberty Style"]
    API["Django REST Backend\nconfig + routing_api"]
    Redis["Upstash Redis REST\nAtomic Lua Quota Windows"]
    TomTom["TomTom APIs\nGeocoding v2 & Routing v1"]
    OpenMeteo["Open-Meteo API\nHourly Weather Forecasts"]

    User -- "Basemap Style & Vector Tiles" --> Tiles
    User -- "GET /api/health/\nGET /api/geocode/\nPOST /api/routes/\nPOST /api/plan/\nPOST /api/forecast/corridor/" --> API
    API -- "EVAL Fixed-Window Quota\n(60s / 3600s / 86400s)" --> Redis
    API -- "HTTPS (Server-Side API Key)" --> TomTom
    API -- "HTTPS Batched Coords\n(15-min TTL Cache)" --> OpenMeteo
    API -. "Automatic Failover (429 / Timeout / 5xx)\nTimeline API (unitGroup=us)" .-> VisualCrossing["Visual Crossing API\nFallback Weather Forecasts"]
```

### Interaction & Workflows

- **Security Boundary:** `TOMTOM_API_KEY` and Upstash Redis credentials live strictly on the backend. The frontend only knows `VITE_API_BASE_URL` and fetches OpenFreeMap vector map assets directly.
- **Route Analysis Workflow (`POST /api/plan/`):**
  1. Validates origin/destination coordinates, explicit-timezone departure timestamp, cargo weight (`0–150,000 lb`), and checkpoint interval (`10`, `25`, `50` mi).
  2. Reserves upstream quota in Redis (when configured) and requests truck routes from TomTom.
  3. Generates road-geometry checkpoints and interpolates UTC ETAs.
  4. Deduplicates checkpoint coordinates and fetches batched hourly forecasts from Open-Meteo.
  5. Evaluates checkpoint risks, aggregates conservative segment risk miles, and returns ranked routes and the backend recommendation.
- **Corridor Heatmap Workflow (`POST /api/forecast/corridor/`):**
  1. Triggered asynchronously after route planning succeeds (never blocks or invalidates route comparison if forecast retrieval fails).
  2. Builds a corridor-masked regular grid (`<= 40` cells) covering all returned route geometries without querying empty bounding-box corners.
  3. Fetches 49 hourly frames (`+0h` to `+48h` from departure) from Open-Meteo and returns compact arrays cached in React state for instant local slider scrubbing.

---

## 5. Risk Calculation

### Weather Thresholds

| Category | Score | Wind Speed (mph) | Rain Rate (`rain + showers`, in/hr) | Snowfall Rate (in/hr) |
| :--- | :---: | :--- | :--- | :--- |
| **Low** | `0` | `< 25` | `< 0.10` | `< 0.5` |
| **Moderate** | `1` | `25` to `< 35` | `0.10` to `< 0.25` | `0.5` to `< 1.0` |
| **High** | `2` | `35` to `< 45` | `0.25` to `< 0.50` | `1.0` to `< 2.0` |
| **Severe** | `3` | `45` to `< 55` | `0.50` to `1.00` (inclusive) | `2.0` to `3.0` (inclusive) |
| **No Travel** | `4` | `>= 55` | `> 1.00` | `> 3.0` |
| **Unknown** | `null` | Missing forecast data | Missing forecast data | Missing forecast data |

### Load-Dependent Wind Rules

Applied using strict greater-than (`>`) cargo load thresholds:
- **Wind `>= 55 mph`:** `No Travel` regardless of load (including `0 lb` empty trucks).
- **Wind `45` to `< 55 mph` AND cargo `> 30,000 lb`:** Escalates to `No Travel`.
- **Wind `35` to `< 45 mph` AND cargo `> 40,000 lb`:** Escalates to `Severe`.

### Boundary, Interpolation, and Aggregation Rules

- **Overlapping Boundaries:** Whenever a numeric threshold touches two adjacent categories (e.g., `25.0 mph`, `0.10 in/hr`, `0.50 in/hr`, `2.0 in/hr`), the **higher risk category** applies.
- **Final Checkpoint Risk:** The maximum score across wind, rain, snow, and load-adjusted wind. If any weather field is missing (`null`), the checkpoint is classified as `Unknown` (never `Low`), except when another observed variable already breaches a `No Travel` threshold—in which case `No Travel` is preserved while weather coverage remains marked incomplete.
- **ETA Interpolation & Unit Conversion:**
  - Cumulative great-circle polyline distances are scaled to TomTom's `lengthInMeters`, and checkpoint ETAs are interpolated in UTC against TomTom `guidance.instructions` cumulative offsets (`routeOffsetInMeters`, `travelTimeInSeconds`).
  - Open-Meteo values are dynamically converted from reported `hourly_units` (`km/h`, `m/s`, `kn` → `mph`; `mm`, `cm` → `in/hr`) without premature rounding before risk classification.
  - Liquid `rain` and convective `showers` are summed into `rain_in_hr` without double counting.
  - Instantaneous wind matches the nearest UTC hour (`_nearest_hour_utc`), while preceding-hour precipitation accumulations match the covering UTC hour end (`_ceil_hour_utc`).
- **Segment Risk Aggregation:** Each road segment between adjacent checkpoints is conservatively assigned the **higher risk** of its two endpoint checkpoints (or `Unknown` if either endpoint lacks weather coverage, unless either endpoint is `No Travel`).

---

## 6. Route Recommendation

Routes are evaluated strictly on the backend and ranked deterministically using lexicographic sorting in the exact priority order:

1. **Fewest Severe-risk miles** (`severe_risk_miles`)
2. **Fewest High-risk miles** (`high_risk_miles`)
3. **Lowest distance-weighted average risk** (`distance_weighted_average_risk`)
4. **Shortest travel time** (`total_duration_seconds`)

### Distance-Weighted Average Risk

$$\text{Average Risk} = \frac{\sum_{i} (\text{Segment Risk Score}_i \times \text{Segment Miles}_i)}{\sum_{i} \text{Rated Segment Miles}_i}$$

Unrounded segment distances derived from route meters are used during aggregation and ranking so display rounding cannot distort route ordering.

### Eligibility & Decision-Support Notice

- Routes with any `No Travel` condition (`no_travel_miles > 0` or any `No Travel` checkpoint) are **excluded** from recommendation eligibility.
- Routes with incomplete weather forecast coverage (`weather_coverage_complete: false`) are **excluded** so unverified segments are never recommended as safe.
- If all routes are ineligible, `recommended_route_id` is returned as `null` alongside the specific exclusion reasons.
- Every recommendation includes an explicit notice that output is **forecast-based decision support under assessment rules, not a guarantee of real-world driving safety**.

---

## 7. API Documentation

All endpoints are served under `/api/`. Errors return sanitized JSON (`{"error": "<code>", "message": "<summary>"}`) without exposing upstream keys or stack traces.

| Endpoint | Method | Purpose | Throttle Scope |
| :--- | :--- | :--- | :--- |
| `/api/health/` | `GET` | Service health & credential readiness check | Exempt |
| `/api/geocode/` | `GET` | Address autocomplete via TomTom Search v2 | `60/min` |
| `/api/routes/` | `POST` | Truck-mode primary + alternative route geometries | `10/min` |
| `/api/plan/` | `POST` | Full routing, checkpoints, weather, risk & recommendation | `5/min` |
| `/api/forecast/corridor/` | `POST` | 49-frame (0–48h) corridor weather heatmap grid | `10/min` |

### `GET /api/health/`

```json
{
  "status": "ok",
  "service": "weather-truck-routing-backend",
  "tomtom_configured": true
}
```

### `GET /api/geocode/?q=Chicago,%20IL`

```json
{
  "query": "Chicago, IL",
  "count": 1,
  "results": [
    {
      "formatted_address": "Chicago, IL",
      "latitude": 41.883229,
      "longitude": -87.632398,
      "country": "United States",
      "region": "Illinois"
    }
  ]
}
```

### `POST /api/routes/`

**Request:**
```json
{
  "origin": { "name": "Chicago, IL", "latitude": 41.8832, "longitude": -87.6324 },
  "destination": { "name": "Indianapolis, IN", "latitude": 39.7684, "longitude": -86.1581 },
  "departure_time": "2026-12-17T08:00:00-06:00",
  "load_weight_lbs": 35000,
  "checkpoint_interval_miles": 25
}
```

**Response (abbreviated schema):**
```json
{
  "origin": { "name": "Chicago, IL", "latitude": 41.8832, "longitude": -87.6324 },
  "destination": { "name": "Indianapolis, IN", "latitude": 39.7684, "longitude": -86.1581 },
  "departure_time": "2026-12-17T08:00:00-06:00",
  "load_weight_lbs": 35000.0,
  "checkpoint_interval_miles": 25,
  "requested_route_count": 3,
  "returned_route_count": 3,
  "message": "Returned 3 genuine routes (1 primary and 2 alternatives).",
  "routes": [
    {
      "route_id": "route-1",
      "is_primary": true,
      "distance_miles": 183.43,
      "distance_meters": 295202,
      "duration_seconds": 11040,
      "duration_formatted": "3h 4m",
      "departure_time": "2026-12-17T08:00:00-06:00",
      "estimated_arrival_time": "2026-12-17T11:04:00-06:00",
      "geometry": { "type": "LineString", "coordinates": [[-87.6324, 41.8832], "..."] },
      "progress_points": [
        { "distance_meters": 0, "distance_miles": 0.0, "travel_time_seconds": 0, "latitude": 41.8832, "longitude": -87.6324 }
      ]
    }
  ]
}
```

### `POST /api/plan/`

Accepts the same request schema as `POST /api/routes/`.

**Response (abbreviated schema):**
```json
{
  "request": {
    "origin": { "name": "Chicago, IL", "latitude": 41.8832, "longitude": -87.6324 },
    "destination": { "name": "Indianapolis, IN", "latitude": 39.7684, "longitude": -86.1581 },
    "departure_time": "2026-12-17T08:00:00-06:00",
    "load_weight_lbs": 35000.0,
    "checkpoint_interval_miles": 25
  },
  "requested_route_count": 3,
  "returned_route_count": 3,
  "message": "Returned 3 genuine routes (1 primary and 2 alternatives).",
  "routes": [
    {
      "route_id": "route-1",
      "is_primary": true,
      "distance_miles": 183.43,
      "duration_seconds": 11040,
      "duration_formatted": "3h 4m",
      "geometry": { "type": "LineString", "coordinates": ["..."] },
      "checkpoints": [
        {
          "checkpoint_id": "route-1-cp-1",
          "latitude": 41.8832,
          "longitude": -87.6324,
          "distance_from_origin_miles": 0.0,
          "estimated_arrival_time": "2026-12-17T14:00:00+00:00",
          "segment_distance_miles": 0.0,
          "weather": {
            "available": true,
            "wind_speed_mph": 10.2,
            "rain_in_hr": 0.0,
            "snowfall_in_hr": 0.0,
            "missing_fields": []
          },
          "risk": {
            "risk_level": "Low",
            "risk_score": 0,
            "component_risks": { "wind": "Low", "rain": "Low", "snow": "Low", "load_adjusted_wind": "Low" },
            "reasons": ["All conditions within Low risk thresholds."]
          }
        }
      ],
      "segments": [
        {
          "segment_index": 0,
          "start_checkpoint_id": "route-1-cp-1",
          "end_checkpoint_id": "route-1-cp-2",
          "distance_miles": 25.0,
          "risk_level": "Low",
          "risk_score": 0,
          "geometry": { "type": "LineString", "coordinates": ["..."] }
        }
      ],
      "summary": {
        "route_id": "route-1",
        "total_distance_miles": 183.43,
        "low_risk_miles": 183.43,
        "moderate_risk_miles": 0.0,
        "high_risk_miles": 0.0,
        "severe_risk_miles": 0.0,
        "no_travel_miles": 0.0,
        "unknown_risk_miles": 0.0,
        "distance_weighted_average_risk": 0.0,
        "overall_max_risk_level": "Low",
        "weather_coverage_complete": true,
        "weather_coverage_percent": 100.0
      }
    }
  ],
  "route_summaries": ["..."],
  "rankings": [
    { "rank": 1, "route_id": "route-1", "eligible": true, "exclusion_reasons": [] }
  ],
  "decision_criteria": [
    "1. Fewest Severe-risk miles",
    "2. Fewest High-risk miles",
    "3. Lowest distance-weighted average risk",
    "4. Shortest travel time"
  ],
  "recommended_route_id": "route-1",
  "recommendation_explanation": "Selected route-1 using lexicographic priority ... Recommendation is decision support based on the supplied assessment rules and forecast data, not a guarantee of real-world driving safety.",
  "weather_coverage_warnings": [],
  "metadata": { "unique_coordinates_queried": 25, "weather_api_calls": 1, "forecast_days_requested": 3 }
}
```

### `POST /api/forecast/corridor/`

**Request:**
```json
{
  "reference_time": "2026-12-17T08:00:00-06:00",
  "routes": [
    {
      "route_id": "route-1",
      "coordinates": [[-87.6324, 41.8832], [-86.1581, 39.7684]]
    }
  ]
}
```

**Response (abbreviated schema):**
```json
{
  "reference_time": "2026-12-17T14:00:00+00:00",
  "timestamps": ["2026-12-17T14:00:00+00:00", "... (49 hourly UTC frames)"],
  "sampling": {
    "strategy": "corridor_grid",
    "cell_lat_deg": 0.3,
    "cell_lon_deg": 0.3963,
    "approx_resolution_miles": 20.7,
    "corridor_buffer_miles": 18.6,
    "sample_count": 32,
    "max_sample_count": 40,
    "bounds": [-88.35, 39.55, -85.85, 42.15]
  },
  "units": { "wind": "mph", "rain": "in/hr", "snow": "in/hr" },
  "cells": [
    {
      "cell_id": "cell-1",
      "latitude": 41.85,
      "longitude": -87.78,
      "wind": [8.4, "... (49 values or null)"],
      "rain": [0.0, "... (49 values or null)"],
      "snow": [0.0, "... (49 values or null)"]
    }
  ],
  "availability": {
    "total_slots": 1568,
    "available_wind_slots": 1568,
    "available_rain_slots": 1568,
    "available_snow_slots": 1568,
    "complete": true,
    "frame_available_cells": [32, "... (49 counts)"]
  },
  "source": "Open-Meteo Weather Forecast API",
  "warnings": [],
  "metadata": { "weather_api_calls": 1, "forecast_days_requested": 3, "cached": false }
}
```

### Error Status Codes

- `400 Bad Request`: Invalid coordinates, non-finite floats, naive/past timestamps, negative or excessive cargo weights, invalid checkpoint intervals, or identical origin/destination.
- `413 Payload Too Large`: Request body exceeds `1 MiB`.
- `429 Too Many Requests`: Per-peer DRF throttle or shared Upstash Redis upstream quota exceeded (includes `Retry-After` when applicable).
- `502 Bad Gateway`: Upstream authentication failure or unexpected provider payload.
- `503 Service Unavailable`: Missing `TOMTOM_API_KEY` or unavailable Redis quota tracker in production mode.
- `504 Gateway Timeout`: Upstream TomTom or Open-Meteo timeout.

---

## 8. Local Installation and Execution

### Prerequisites

- Python `3.13+` with `venv`
- Node.js `20+` and `npm`
- A TomTom Developer API key (Routing and Search/Geocoding API access)
- *(Optional for local development)* An Upstash Redis REST database if testing shared quota enforcement

### 1. Backend Setup

From the project root (`D:\weather-truck-routing`):

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

*(Use `requirements.txt` for runtime-only production dependencies, or `requirements-dev.txt` to include `fakeredis[lua]` for quota unit tests.)*

### 2. Frontend Setup

```powershell
cd frontend
npm install
```

### 3. Environment Configuration

Create `.env` in the repository root from `.env.example`, and `frontend/.env` from `frontend/.env.example`:

```powershell
Copy-Item .env.example .env
Copy-Item frontend\.env.example frontend\.env
```

Set `TOMTOM_API_KEY` and `DJANGO_DEBUG=True` in `.env` for local development. Leave `UPSTASH_REDIS_REST_URL` and `UPSTASH_REDIS_REST_TOKEN` blank locally unless validating shared Redis quota enforcement.

### 4. Start Both Services

**Terminal 1 — Django Backend (`http://127.0.0.1:8000`):**
```powershell
.\.venv\Scripts\python.exe backend\manage.py runserver 8000
```

**Terminal 2 — React Frontend (`http://localhost:5173`):**
```powershell
cd frontend
npm run dev -- --port 5173
```

---

## 9. Environment Variables

### Backend Environment Variables (`.env` — Server-Side Only)

| Variable | Required | Default / Local Value | Purpose |
| :--- | :---: | :--- | :--- |
| `TOMTOM_API_KEY` | Yes | *(none)* | TomTom Search & Routing API key (never expose to frontend) |
| `VISUAL_CROSSING_API_KEY` | Fallback | *(blank)* | Visual Crossing Timeline Weather API key for automatic failover on Open-Meteo `429`/timeout/`5xx` (never expose to frontend) |
| `DJANGO_SECRET_KEY` | Prod | Insecure dev fallback when `DJANGO_DEBUG=True` | Django cryptographic secret (`>= 50` chars in prod) |
| `DJANGO_DEBUG` | No | `False` (`True` recommended locally) | Enables local debug behavior; disabled in production |
| `DJANGO_PRODUCTION` | No | `False` (auto-enabled if `RENDER=true`) | Enforces HTTPS redirects, HSTS, strict hosts, and Redis |
| `DJANGO_ALLOWED_HOSTS` | Prod | `localhost,127.0.0.1` | Comma-separated allowed hostnames (wildcards rejected in prod) |
| `CORS_ALLOWED_ORIGINS` | Prod | `http://localhost:5173,http://127.0.0.1:5173` | Comma-separated frontend origins (HTTPS required in prod) |
| `UPSTASH_REDIS_REST_URL` | Prod | Blank locally | HTTPS Upstash Redis REST base URL (no path/query/credentials) |
| `UPSTASH_REDIS_REST_TOKEN` | Prod | Blank locally | Upstash Redis REST Bearer token |
| `UPSTREAM_QUOTA_TOMTOM_ROUTING` | No | `12,60,150` | Minute, hour, day shared TomTom Routing call limits |
| `UPSTREAM_QUOTA_TOMTOM_GEOCODING` | No | `45,140,350` | Minute, hour, day shared TomTom Geocoding call limits |
| `UPSTREAM_QUOTA_OPEN_METEO` | No | `160,700,2200` | Minute, hour, day shared Open-Meteo location-batch limits |
| `UPSTREAM_QUOTA_VISUAL_CROSSING` | No | `150,450,900` | Minute, hour, day shared Visual Crossing fallback location limits (below `1,000`/day free plan) |
| `EXTERNAL_API_TIMEOUT_SECONDS` | No | `25` | HTTP timeout for TomTom and Open-Meteo requests |

### Frontend Environment Variables (`frontend/.env` — Public Bundle)

| Variable | Required | Default | Purpose |
| :--- | :---: | :--- | :--- |
| `VITE_API_BASE_URL` | No | `http://127.0.0.1:8000` | Base URL of the Django backend API |

> **Security Rule:** Never store `TOMTOM_API_KEY`, `UPSTASH_REDIS_REST_TOKEN`, or `DJANGO_SECRET_KEY` in `frontend/.env` or any `VITE_*` variable, as Vite embeds `VITE_*` values into client-side JavaScript bundles.

---

## 10. Testing and Verification

### Automated Test Suites (Mocked External Providers)

All automated backend and frontend tests mock TomTom, Open-Meteo, and Redis (`fakeredis`), so routine runs do not consume external API quotas.

- **Django System Check & Backend Suite (77 tests):**
  *(If `.env` defines live Upstash Redis credentials, clear them in the shell environment before running tests so local mocked tests do not reserve against live Redis.)*
  ```powershell
  $env:UPSTASH_REDIS_REST_URL=" "; $env:UPSTASH_REDIS_REST_TOKEN=" "; $env:DJANGO_DEBUG="True"
  .\.venv\Scripts\python.exe backend\manage.py check
  .\.venv\Scripts\python.exe backend\manage.py test routing_api.tests --verbosity=2
  ```
  - Verified result: **77 passed** (`OK`).

- **React / Vitest Frontend Suite (17 tests across 6 files) & Production Build:**
  ```powershell
  cd frontend
  npm test
  npm run build
  ```
  - Verified result: **17 passed** (`6` test files), production bundle build succeeded.

### Standalone Validation Scripts

- **External API Readiness (`scripts/validate_apis.py`):**
  ```powershell
  python scripts/validate_apis.py
  ```
- **Upstash Redis Connectivity & Quota Compatibility (`scripts/validate_redis.py`):**
  ```powershell
  python scripts/validate_redis.py
  ```
  - Independently verifies 6 checks against Upstash Redis REST using temporary keys under `weather-truck-routing:validate:*` and removes them after execution:
    1. Redis connection (`PING` over TLS)
    2. Write and read permissions (`SET` / `GET`)
    3. Key expiration (`SET EX 2`, `PTTL`, post-expiry `GET` returning `null`)
    4. Atomic counter operations (`INCR`, `INCRBY`, `EXPIRE`)
    5. Exact Lua `EVAL` compatibility with `RESERVE_LUA` in `backend/routing_api/services/quota.py`
    6. Temporary key cleanup (`DEL` + `EXISTS == 0`)

---

## 11. Performance and Reliability

- **Batched Weather Requests:** Groups up to `40` coordinates per Open-Meteo HTTP call (`MAX_COORDS_PER_BATCH = 40`) with bounded retries (`MAX_RETRIES = 2`) on timeouts and `5xx` responses, stopping immediately on `429`.
- **Coordinate Deduplication:** Checkpoint coordinates are rounded to 3 decimal places (`~110 m`) before querying Open-Meteo; corridor heatmap samples deduplicate onto a regular route-masked grid (`<= 40` cells).
- **Automatic Weather Failover:** Checks cache first, queries Open-Meteo (primary), and automatically fails over to Visual Crossing Timeline Weather API (`unitGroup=us`, `include=hours`, bounded concurrency `2`, `preciptype`-aware liquid vs. frozen precipitation separation) whenever Open-Meteo is in cooldown or returns `429`, timeout, or `5xx`, preserving per-checkpoint and corridor `source` attribution.
- **Multi-Tier Caching & Cooldown Respect:** Backend maintains a thread-safe, bounded LRU+TTL forecast cache (`256` entries, `15`-minute TTL) backed by fail-open Upstash Redis sharing across Gunicorn workers (`weather-truck-routing:forecast:*`), reuses cached multi-day forecasts for shorter horizons, logs provider `429` diagnostics, propagates `Retry-After` / `X-RateLimit-Reset` headers, and enforces service-scoped per-provider cooldowns (`weather-truck-routing:cooldown:*`). Frontend caches all 49 corridor forecast frames in React state.
- **Shared Quota & Abuse Protection:** Combines per-peer DRF `ScopedRateThrottle`, a `1 MiB` request body limit, a `1,000`-checkpoint route cap, and atomic Upstash Redis Lua fixed-window quota enforcement across workers.
- **Local Heatmap Updates:** Scrubbing the 0–48-hour slider or switching `Wind`/`Rain`/`Snow` modes updates only the existing MapLibre GeoJSON source inside `requestAnimationFrame`—triggering zero network requests, preserving map zoom/center, and leaving route recommendations untouched.

---

## 12. Assumptions and Limitations

- **Alternative Route Availability:** TomTom may return fewer than three genuine routes on corridors without viable commercial truck alternatives; duplicate geometry sequences are filtered and actual counts are reported.
- **Forecast Horizon & Missing Data:** Open-Meteo hourly coverage extends up to `16` days. Departure times or 48-hour slider frames beyond available coverage are marked `Unknown` rather than defaulted to zero.
- **Conservative Segment Risk:** Segment risk takes the maximum risk of its two bounding checkpoints, which can overstate risk over long intervals (`50` mi) if localized weather sits near one endpoint.
- **Corridor Heatmap Resolution:** Sampling is capped at `40` grid cells (`MAX_CORRIDOR_SAMPLES = 40`) with adaptive cell sizing (`0.20°` to `0.75°+`), showing discrete cell-center forecasts without spatial smoothing.
- **Truck Profile & Cargo Limit:** Cargo load (`0–150,000 lb`) drives wind risk escalation without assuming an arbitrary tare weight. TomTom routing requests use a generic truck profile (`2.55 m` width, `4.0 m` height) without axle or bridge-formula weight inputs.
- **Free-Tier & Cold-Start Constraints:** Evaluation/freemium TomTom, Open-Meteo, and Upstash Redis quotas limit concurrent heavy traffic. On Render's free web service tier, the backend spins down after inactivity so the first request after idle periods can take ~30–60+ seconds to wake up, and shared regional outbound NAT IPs can hit Open-Meteo's per-IP daily limit (`10,000`/day until `00:00 UTC`), returning `HTTP 429` with a `Retry-After` header. If the hosted backend is temporarily rate-limited by Open-Meteo on Render's shared NAT IP, run the full local demonstration stack (`http://localhost:5173` → `http://127.0.0.1:8000`) using Section 8 above.
- **Decision-Support Disclaimer:** All route risk classifications and recommendations are forecast-based decision support derived from assessment rules and are not a guarantee of real-world road safety.

---

## 13. Deployment

The application is deployed on **Render** (free tier):

- **Live Frontend (Static Site):** https://weather-truck-routing-4fdk.onrender.com
- **Live Backend (Web Service):** https://weather-truck-routing-backend-us.onrender.com
- **Backend Health Endpoint:** https://weather-truck-routing-backend-us.onrender.com/api/health/ *(Note: All backend routes are mounted under `/api/`, so `/` returns `404 Not Found` by design.)*

### Deployment Architecture

- **Frontend Edge (Render Static Site):** Serves the production Vite/React bundle (`https://weather-truck-routing-4fdk.onrender.com`) over HTTPS. The browser fetches basemap styles, glyphs, and vector tiles directly from OpenFreeMap, and sends API requests (`GET /api/health/`, `GET /api/geocode/`, `POST /api/plan/`, `POST /api/forecast/corridor/`) to `VITE_API_BASE_URL`.
- **Backend API (Render Web Service — Oregon):** Runs Django 5.2 + DRF under Gunicorn (`2` workers, `2` threads) behind Render's TLS proxy (`SECURE_PROXY_SSL_HEADER`, `SECURE_SSL_REDIRECT`, HSTS, strict `DJANGO_ALLOWED_HOSTS`, and HTTPS-only `CORS_ALLOWED_ORIGINS`). Holds `TOMTOM_API_KEY` and Upstash credentials strictly server-side.
- **Shared Quota & Upstream Providers:** Reserves fixed-window budgets in Upstash Redis over HTTPS REST (`EVAL` Lua script) before calling TomTom Search/Routing (`verify=True`) and batched Open-Meteo forecasts (`verify=True`, `15`-minute in-memory TTL cache).

### Service Configuration

- **Backend Web Service (`weather-truck-routing-backend-us` — Python 3 / Gunicorn, Free Plan):**
  - Branch: `main`
  - Root directory: *(blank — `requirements.txt` is at the repository root)*
  - Build command: `python -m pip install -r requirements.txt`
  - Start command: `python -m gunicorn --chdir backend --bind "0.0.0.0:$PORT" --workers 2 --threads 2 --timeout 120 config.wsgi:application`
  - Health check path: `/api/health/` (exempt from SSL redirect for internal ingress checks)
  - Environment variables: `RENDER=true` (set automatically by Render), `PYTHON_VERSION=3.13.15`, `DJANGO_DEBUG=False`, `DJANGO_PRODUCTION=True`, `DJANGO_SECRET_KEY` (50+ random chars), `DJANGO_ALLOWED_HOSTS` (assigned backend hostname), `CORS_ALLOWED_ORIGINS` (assigned HTTPS frontend origin), `TOMTOM_API_KEY`, `UPSTASH_REDIS_REST_URL`, and `UPSTASH_REDIS_REST_TOKEN`.
- **Frontend Static Site (`weather-truck-routing` — Vite, Free Plan):**
  - Branch: `main`
  - Root directory: `frontend`
  - Build command: `npm ci && npm run build`
  - Publish directory: `dist`
  - Build-time environment variables: `NODE_VERSION=22.12.0`, `VITE_API_BASE_URL=https://weather-truck-routing-backend-us.onrender.com` (never add TomTom, Upstash, or Django secrets to `VITE_*` variables).

> **Cold-Start Note:** Render free-tier web services sleep after inactivity. If the header initially shows a connection check or takes ~30–60s on first load, allow the backend instance to wake up.

---

## 14. Data Sources and Attribution

- **Routing & Geocoding:** Powered by [TomTom](https://www.tomtom.com/) ([TomTom Developer Portal](https://developer.tomtom.com/)).
- **Weather Forecasts:** Primary weather data provided by [Open-Meteo](https://open-meteo.com/) under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/); automatic fallback weather data powered by [Visual Crossing](https://www.visualcrossing.com/) (`Timeline Weather API`), normalized by the backend into mph and inches/hour with per-source transparency displayed in the UI.
- **Basemap & Map Rendering:** Rendered with [MapLibre GL JS](https://maplibre.org/) using vector tiles and styles from [OpenFreeMap](https://openfreemap.org/#attribution), [OpenMapTiles](https://openmaptiles.org/), and [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors ([ODbL](https://opendatacommons.org/licenses/odbl/)).
