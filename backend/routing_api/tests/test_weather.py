"""Automated tests for Open-Meteo weather integration and unit normalization."""

from datetime import datetime, timezone
import json
import time
from unittest.mock import Mock, patch

import fakeredis
import requests
from django.test import SimpleTestCase, override_settings
from rest_framework.test import APIClient

from routing_api.exceptions import ExternalServiceError, UpstreamRateLimitError, UpstreamTimeoutError
from routing_api.services.weather import (
    attach_weather_to_checkpoints,
    clear_weather_cache,
    fetch_hourly_forecasts,
)


def _mock_open_meteo_payload(
    lat: float,
    lon: float,
    times: list[str],
    wind: list[float | None],
    rain: list[float | None],
    showers: list[float | None],
    snow: list[float | None],
    wind_unit: str = "km/h",
    rain_unit: str = "mm",
    snow_unit: str = "cm",
) -> dict:
    return {
        "latitude": lat,
        "longitude": lon,
        "hourly_units": {
            "time": "iso8601",
            "wind_speed_10m": wind_unit,
            "rain": rain_unit,
            "showers": rain_unit,
            "snowfall": snow_unit,
        },
        "hourly": {
            "time": times,
            "wind_speed_10m": wind,
            "rain": rain,
            "showers": showers,
            "snowfall": snow,
        },
    }


@override_settings(VISUAL_CROSSING_API_KEY="")
class WeatherServiceTests(SimpleTestCase):
    def setUp(self):
        clear_weather_cache()

    @patch("routing_api.services.weather.requests.get")
    def test_unit_conversions_and_rain_plus_showers_without_double_counting(self, mock_get):
        mock_resp = Mock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = _mock_open_meteo_payload(
            lat=41.88,
            lon=-87.63,
            times=["2026-12-17T14:00", "2026-12-17T15:00"],
            wind=[40.2336, 16.0934],  # 25.0 mph, 10.0 mph
            rain=[12.7, 0.0],  # 0.50 in, 0.0 in
            showers=[6.35, 0.0],  # 0.25 in -> total 0.75 in
            snow=[2.54, 0.0],  # 1.00 in
        )
        mock_get.return_value = mock_resp

        forecasts, calls = fetch_hourly_forecasts([(41.88, -87.63)], forecast_days=3)
        self.assertEqual(calls, 1)
        entry = forecasts[(41.88, -87.63)]["by_hour"]["2026-12-17T14:00:00+00:00"]
        self.assertAlmostEqual(entry["wind_speed_mph"], 25.0, places=1)
        self.assertAlmostEqual(entry["rain_in_hr"], 0.75, places=3)
        self.assertAlmostEqual(entry["snowfall_in_hr"], 1.0, places=3)

    @patch("routing_api.services.weather.requests.get")
    def test_timestamp_matching_preceding_hour_precip_and_multiple_coords(self, mock_get):
        mock_resp = Mock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = [
            _mock_open_meteo_payload(
                lat=41.88,
                lon=-87.63,
                times=["2026-12-17T14:00", "2026-12-17T15:00"],
                wind=[16.0934, 32.1869],
                rain=[0.0, 25.4],  # 1.0 in during 14:00-15:00 (timestamp 15:00)
                showers=[0.0, 0.0],
                snow=[0.0, 0.0],
            ),
            _mock_open_meteo_payload(
                lat=39.77,
                lon=-86.16,
                times=["2026-12-17T14:00", "2026-12-17T15:00"],
                wind=[8.0, 8.0],
                rain=[0.0, 0.0],
                showers=[0.0, 0.0],
                snow=[0.0, 5.08],  # 2.0 in
            ),
        ]
        mock_get.return_value = mock_resp

        # ETA 14:20 UTC -> wind at 14:00 (nearest), precip at 15:00 (preceding hour covering 14:20)
        cp1 = {"latitude": 41.88, "longitude": -87.63, "_eta_utc": datetime(2026, 12, 17, 14, 20, tzinfo=timezone.utc)}
        cp2 = {"latitude": 39.77, "longitude": -86.16, "_eta_utc": datetime(2026, 12, 17, 14, 20, tzinfo=timezone.utc)}
        meta = attach_weather_to_checkpoints([({}, [cp1, cp2], [])])

        self.assertEqual(meta["weather_api_calls"], 1)
        self.assertEqual(meta["unique_coordinates_queried"], 2)
        self.assertAlmostEqual(cp1["weather"]["rain_in_hr"], 1.0, places=2)
        self.assertAlmostEqual(cp1["weather"]["wind_speed_mph"], 10.0, places=1)
        self.assertAlmostEqual(cp2["weather"]["snowfall_in_hr"], 2.0, places=2)

    @patch("routing_api.services.weather.requests.get")
    def test_missing_values_and_out_of_range_eta_never_treated_as_zero(self, mock_get):
        mock_resp = Mock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = _mock_open_meteo_payload(
            lat=41.88,
            lon=-87.63,
            times=["2026-12-17T14:00"],
            wind=[None],
            rain=[0.0],
            showers=[0.0],
            snow=[0.0],
        )
        mock_get.return_value = mock_resp

        cp_missing = {"latitude": 41.88, "longitude": -87.63, "_eta_utc": datetime(2026, 12, 17, 14, 0, tzinfo=timezone.utc)}
        cp_beyond = {"latitude": 41.88, "longitude": -87.63, "_eta_utc": datetime(2026, 12, 25, 14, 0, tzinfo=timezone.utc)}
        attach_weather_to_checkpoints([({}, [cp_missing, cp_beyond], [])])

        self.assertFalse(cp_missing["weather"]["available"])
        self.assertIn("wind_speed_mph", cp_missing["weather"]["missing_fields"])
        self.assertFalse(cp_beyond["weather"]["available"])

    @patch("routing_api.services.weather.time.sleep", return_value=None)
    @patch("routing_api.services.weather.requests.get")
    def test_provider_timeout_and_failure(self, mock_get, _mock_sleep):
        mock_get.side_effect = requests.Timeout("timed out")
        with self.assertRaises(UpstreamTimeoutError):
            fetch_hourly_forecasts([(41.88, -87.63)], forecast_days=3)

        mock_get.side_effect = None
        mock_resp = Mock()
        mock_resp.status_code = 502
        mock_get.return_value = mock_resp
        with self.assertRaises(ExternalServiceError):
            fetch_hourly_forecasts([(41.88, -87.63)], forecast_days=3)

    @patch("routing_api.services.weather.requests.get")
    def test_cached_multiday_forecast_reused_for_shorter_horizon(self, mock_get):
        mock_resp = Mock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = _mock_open_meteo_payload(
            lat=41.88,
            lon=-87.63,
            times=["2026-12-17T14:00"],
            wind=[16.0934],
            rain=[0.0],
            showers=[0.0],
            snow=[0.0],
        )
        mock_get.return_value = mock_resp

        _, calls_first = fetch_hourly_forecasts([(41.88, -87.63)], forecast_days=4)
        forecasts_second, calls_second = fetch_hourly_forecasts([(41.88, -87.63)], forecast_days=3)

        self.assertEqual(calls_first, 1)
        self.assertEqual(calls_second, 0)
        self.assertIn((41.88, -87.63), forecasts_second)
        mock_get.assert_called_once()

    @patch("routing_api.services.weather.requests.get")
    def test_rate_limit_propagates_retry_after_and_enforces_cooldown(self, mock_get):
        cached_resp = Mock()
        cached_resp.status_code = 200
        cached_resp.json.return_value = _mock_open_meteo_payload(
            lat=41.88,
            lon=-87.63,
            times=["2026-12-17T14:00"],
            wind=[10.0],
            rain=[0.0],
            showers=[0.0],
            snow=[0.0],
        )
        rate_limited_resp = Mock()
        rate_limited_resp.status_code = 429
        rate_limited_resp.headers = {
            "Retry-After": "45",
            "X-RateLimit-Limit": "600.0",
            "X-RateLimit-Remaining": "0.0",
        }
        rate_limited_resp.json.return_value = {"error": True, "reason": "Minutely API request limit exceeded"}
        mock_get.side_effect = [cached_resp, rate_limited_resp]

        # Seed cache for (41.88, -87.63)
        fetch_hourly_forecasts([(41.88, -87.63)], forecast_days=3)

        # Uncached coordinate hits 429 and records 45s cooldown
        with self.assertRaises(UpstreamRateLimitError) as exc:
            fetch_hourly_forecasts([(39.77, -86.16)], forecast_days=3)
        self.assertEqual(exc.exception.retry_after, 45)

        # Subsequent uncached call during cooldown fails fast without hitting Open-Meteo
        with self.assertRaises(UpstreamRateLimitError) as exc2:
            fetch_hourly_forecasts([(39.77, -86.16)], forecast_days=3)
        self.assertGreater(exc2.exception.retry_after, 0)
        self.assertEqual(mock_get.call_count, 2)

        # Cached coordinate still succeeds during cooldown
        cached_data, calls = fetch_hourly_forecasts([(41.88, -87.63)], forecast_days=3)
        self.assertEqual(calls, 0)
        self.assertIn((41.88, -87.63), cached_data)

    @patch("routing_api.services.weather.requests.get")
    def test_endpoint_emits_retry_after_header_from_x_ratelimit_reset(self, mock_get):
        mock_resp = Mock()
        mock_resp.status_code = 429
        mock_resp.headers = {"X-RateLimit-Reset": str(int(time.time()) + 30)}
        mock_resp.json.return_value = {"error": True, "reason": "Minutely limit exceeded"}
        mock_get.return_value = mock_resp

        client = APIClient(REMOTE_ADDR="192.0.2.55")
        resp = client.post(
            "/api/forecast/corridor/",
            {
                "reference_time": "2027-01-10T12:00:00Z",
                "routes": [{"route_id": "r1", "coordinates": [[-87.63, 41.88], [-86.16, 39.77]]}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 429)
        self.assertEqual(resp.json()["error"], "upstream_rate_limit")
        self.assertIn("Retry-After", resp)
        self.assertGreaterEqual(int(resp["Retry-After"]), 25)
        self.assertLessEqual(int(resp["Retry-After"]), 35)

    @override_settings(
        UPSTASH_REDIS_REST_URL="https://redis.example.com",
        UPSTASH_REDIS_REST_TOKEN="test-token",
    )
    @patch("routing_api.services.weather.reserve_upstream_quota")
    @patch("routing_api.services.weather.requests.post")
    @patch("routing_api.services.weather.requests.get")
    def test_shared_redis_cache_reused_across_workers_and_fails_open(self, mock_get, mock_post, _mock_quota):
        redis_srv = fakeredis.FakeServer()

        def fake_pipeline(url, *, json, headers, timeout, allow_redirects):
            with fakeredis.FakeRedis(server=redis_srv) as r:
                out = []
                for cmd in json:
                    res = r.execute_command(*cmd)
                    if isinstance(res, bytes):
                        res = res.decode("utf-8")
                    out.append({"result": res})
            return Mock(status_code=200, json=Mock(return_value=out))

        mock_post.side_effect = fake_pipeline
        mock_get.return_value = Mock(
            status_code=200,
            json=Mock(
                return_value=_mock_open_meteo_payload(
                    lat=41.88,
                    lon=-87.63,
                    times=["2026-12-17T14:00"],
                    wind=[16.0934],
                    rain=[0.0],
                    showers=[0.0],
                    snow=[0.0],
                )
            ),
        )

        # Worker 1 populates both local cache and Redis
        _, calls1 = fetch_hourly_forecasts([(41.88, -87.63)], forecast_days=4)
        self.assertEqual(calls1, 1)

        # Simulate Worker 2 (fresh local cache) requesting shorter horizon
        clear_weather_cache()
        forecasts2, calls2 = fetch_hourly_forecasts([(41.88, -87.63)], forecast_days=3)
        self.assertEqual(calls2, 0)
        self.assertIn((41.88, -87.63), forecasts2)
        mock_get.assert_called_once()

        # Simulate Redis timeout: weather service fails open to Open-Meteo cleanly
        clear_weather_cache()
        mock_post.side_effect = requests.Timeout("redis timeout")
        _, calls3 = fetch_hourly_forecasts([(39.77, -86.16)], forecast_days=3)
        self.assertEqual(calls3, 1)
