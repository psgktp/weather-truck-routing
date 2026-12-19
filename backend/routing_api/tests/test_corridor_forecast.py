"""Automated tests for corridor sampling and POST /api/forecast/corridor/."""

from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

import requests
from django.test import SimpleTestCase, override_settings
from django.utils import timezone as dj_tz
from rest_framework.test import APIClient

from routing_api.services.corridor_forecast import (
    FORECAST_HOURS_COUNT,
    MAX_CORRIDOR_SAMPLES,
    generate_corridor_grid,
)
from routing_api.services.weather import clear_weather_cache


def _build_49h_open_meteo_entry(
    lat: float,
    lon: float,
    start_utc: datetime,
    missing_hours: set[int] | None = None,
) -> dict:
    base = start_utc.replace(minute=0, second=0, microsecond=0)
    missing_hours = missing_hours or set()
    times = []
    wind = []
    rain = []
    showers = []
    snow = []
    for h in range(52):
        dt = base + timedelta(hours=h)
        times.append(dt.strftime("%Y-%m-%dT%H:%M"))
        if h in missing_hours:
            wind.append(None)
            rain.append(None)
            showers.append(None)
            snow.append(None)
        else:
            wind.append(16.0934 + h * 0.5)  # km/h
            rain.append(2.54 if h % 5 == 0 else 0.0)  # mm
            showers.append(0.0)
            snow.append(1.27 if h % 7 == 0 else 0.0)  # cm

    return {
        "latitude": lat,
        "longitude": lon,
        "hourly_units": {
            "time": "iso8601",
            "wind_speed_10m": "km/h",
            "rain": "mm",
            "showers": "mm",
            "snowfall": "cm",
        },
        "hourly": {
            "time": times,
            "wind_speed_10m": wind,
            "rain": rain,
            "showers": showers,
            "snowfall": snow,
        },
    }


class CorridorGridSamplingTests(SimpleTestCase):
    def test_diagonal_route_avoids_full_rectangular_bbox_corners(self):
        # Diagonal SW -> NE corridor; corners (NW and SE) should NOT be sampled
        route = {
            "route_id": "route-1",
            "coordinates": [[-90.0, 36.0], [-87.0, 39.0], [-84.0, 42.0]],
        }
        cells, meta = generate_corridor_grid([route])
        self.assertGreaterEqual(len(cells), 3)
        self.assertLessEqual(len(cells), MAX_CORRIDOR_SAMPLES)

        # Top-left corner (-90, 42) is > 250 miles from diagonal corridor and must be excluded
        nw_cells = [c for c in cells if c["latitude"] > 41.0 and c["longitude"] < -89.0]
        self.assertEqual(nw_cells, [])
        self.assertEqual(meta["sample_count"], len(cells))

    def test_overlapping_routes_deduplicate_cells(self):
        r1 = {"route_id": "route-1", "coordinates": [[-87.63, 41.88], [-86.16, 39.77]]}
        r2 = {"route_id": "route-2", "coordinates": [[-87.63, 41.88], [-86.16, 39.77]]}
        cells_single, _ = generate_corridor_grid([r1])
        cells_double, _ = generate_corridor_grid([r1, r2])
        self.assertEqual(len(cells_single), len(cells_double))

    def test_adaptive_resolution_enforces_max_samples_for_long_corridor(self):
        # Very long cross-country corridor (Los Angeles to New York)
        long_route = {
            "route_id": "route-long",
            "coordinates": [[-118.24, 34.05], [-96.80, 39.09], [-74.01, 40.71]],
        }
        cells, meta = generate_corridor_grid([long_route])
        self.assertGreaterEqual(len(cells), 5)
        self.assertLessEqual(len(cells), MAX_CORRIDOR_SAMPLES)
        self.assertGreater(meta["cell_lat_deg"], 0.75)


@override_settings(VISUAL_CROSSING_API_KEY="")
class CorridorForecastEndpointTests(SimpleTestCase):
    def setUp(self):
        clear_weather_cache()
        self.client = APIClient()
        self.ref_dt = (dj_tz.now() + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
        self.valid_payload = {
            "reference_time": self.ref_dt.isoformat(),
            "routes": [
                {
                    "route_id": "route-1",
                    "coordinates": [[-87.6324, 41.8832], [-86.1581, 39.7684]],
                }
            ],
        }

    def test_endpoint_validation_errors(self):
        # Missing timezone
        bad_tz = dict(self.valid_payload, reference_time="2027-01-10T12:00:00")
        self.assertEqual(
            self.client.post("/api/forecast/corridor/", bad_tz, format="json").status_code,
            400,
        )

        # Past timestamp (> 1h ago)
        past = dict(
            self.valid_payload,
            reference_time=(dj_tz.now() - timedelta(hours=3)).isoformat(),
        )
        self.assertEqual(
            self.client.post("/api/forecast/corridor/", past, format="json").status_code,
            400,
        )

        # Out-of-bounds coordinates
        bad_coords = {
            "reference_time": self.ref_dt.isoformat(),
            "routes": [{"route_id": "r1", "coordinates": [[-200.0, 41.0], [-86.0, 39.0]]}],
        }
        self.assertEqual(
            self.client.post("/api/forecast/corridor/", bad_coords, format="json").status_code,
            400,
        )

        # Empty routes
        empty_routes = {"reference_time": self.ref_dt.isoformat(), "routes": []}
        self.assertEqual(
            self.client.post("/api/forecast/corridor/", empty_routes, format="json").status_code,
            400,
        )

    @patch("routing_api.services.weather.requests.get")
    def test_returns_49_frames_handles_missing_and_caches(self, mock_get):
        def _fake_get(url, params=None, **kwargs):
            lats = [float(x) for x in params["latitude"].split(",")]
            lons = [float(x) for x in params["longitude"].split(",")]
            payload = []
            for idx, (lat, lon) in enumerate(zip(lats, lons)):
                # Leave hour 10 missing on first cell to verify null != 0 handling
                missing = {10} if idx == 0 else set()
                payload.append(
                    _build_49h_open_meteo_entry(lat, lon, self.ref_dt.astimezone(timezone.utc), missing)
                )
            resp = Mock()
            resp.status_code = 200
            resp.json.return_value = payload[0] if len(payload) == 1 else payload
            return resp

        mock_get.side_effect = _fake_get

        resp1 = self.client.post("/api/forecast/corridor/", self.valid_payload, format="json")
        self.assertEqual(resp1.status_code, 200)
        data1 = resp1.json()

        self.assertEqual(len(data1["timestamps"]), FORECAST_HOURS_COUNT)
        self.assertEqual(data1["units"], {"wind": "mph", "rain": "in/hr", "snow": "in/hr"})
        self.assertFalse(data1["availability"]["complete"])
        self.assertTrue(len(data1["warnings"]) > 0)
        # Missing frame at hour 10 on cell-1 must be None (not 0.0)
        self.assertIsNone(data1["cells"][0]["wind"][10])
        self.assertIsNone(data1["cells"][0]["rain"][10])
        self.assertIsNone(data1["cells"][0]["snow"][10])
        self.assertEqual(data1["metadata"]["weather_api_calls"], 1)
        self.assertFalse(data1["metadata"]["cached"])

        # Second identical request hits cache with 0 API calls
        resp2 = self.client.post("/api/forecast/corridor/", self.valid_payload, format="json")
        self.assertEqual(resp2.status_code, 200)
        data2 = resp2.json()
        self.assertEqual(data2["metadata"]["weather_api_calls"], 0)
        self.assertTrue(data2["metadata"]["cached"])
        self.assertEqual(mock_get.call_count, 1)

    @patch("routing_api.services.weather.time.sleep", return_value=None)
    @patch("routing_api.services.weather.requests.get")
    def test_provider_timeout_and_rate_limit_return_clean_errors(self, mock_get, _sleep):
        mock_get.side_effect = requests.Timeout("timed out")
        resp_timeout = self.client.post("/api/forecast/corridor/", self.valid_payload, format="json")
        self.assertEqual(resp_timeout.status_code, 504)
        self.assertEqual(resp_timeout.json()["error"], "upstream_timeout")

        mock_get.side_effect = None
        mock_resp = Mock()
        mock_resp.status_code = 429
        mock_get.return_value = mock_resp
        resp_429 = self.client.post("/api/forecast/corridor/", self.valid_payload, format="json")
        self.assertEqual(resp_429.status_code, 429)
        self.assertEqual(resp_429.json()["error"], "upstream_rate_limit")
