"""Automated regression tests for Visual Crossing fallback and automatic failover."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

import fakeredis
import requests
from django.test import SimpleTestCase, override_settings
from django.utils import timezone as dj_tz
from rest_framework.test import APIClient

from routing_api.exceptions import UpstreamRateLimitError
from routing_api.services.quota import WINDOW_SECONDS
from routing_api.services.visual_crossing import normalize_visual_crossing_forecast
from routing_api.services.weather import (
    attach_weather_to_checkpoints,
    clear_weather_cache,
    fetch_hourly_forecasts,
)
from routing_api.tests.test_routes import _build_mock_route


def _vc_payload(lat: float, lon: float, hours: list[dict]) -> dict:
    return {
        "queryCost": 1,
        "latitude": lat,
        "longitude": lon,
        "days": [{"hours": hours}],
    }


def _om_payload(lat: float, lon: float, times: list[str], wind_kmh: float = 16.0934) -> dict:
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
            "wind_speed_10m": [wind_kmh for _ in times],
            "rain": [0.0 for _ in times],
            "showers": [0.0 for _ in times],
            "snowfall": [0.0 for _ in times],
        },
    }


@override_settings(VISUAL_CROSSING_API_KEY="vc-secret-test-key")
class VisualCrossingFallbackTests(SimpleTestCase):
    def setUp(self):
        clear_weather_cache()
        self.addCleanup(clear_weather_cache)

    def test_normalization_precip_types_and_missing_values(self):
        t0 = int(datetime(2026, 12, 19, 14, 0, tzinfo=timezone.utc).timestamp())
        payload = _vc_payload(
            41.88,
            -87.63,
            [
                # Pure rain
                {"datetimeEpoch": t0, "windspeed": 18.0, "precip": 0.30, "preciptype": ["rain"], "snow": 0.0},
                # Pure snow: precip is liquid equivalent SWE, so rain must be 0.0
                {"datetimeEpoch": t0 + 3600, "windspeed": 22.0, "precip": 0.20, "preciptype": ["snow"], "snow": 2.0},
                # Mixed rain+snow: liquid rain cannot be separated reliably -> None (Unknown)
                {"datetimeEpoch": t0 + 7200, "windspeed": 28.0, "precip": 0.40, "preciptype": ["rain", "snow"], "snow": 1.5},
                # Non-zero precip without preciptype + missing snow -> None
                {"datetimeEpoch": t0 + 10800, "windspeed": 12.0, "precip": 0.15, "preciptype": None, "snow": None},
                # Zero precip -> rain 0.0 even when preciptype is None
                {"datetimeEpoch": t0 + 14400, "windspeed": 8.0, "precip": 0.0, "preciptype": None, "snow": 0.0},
            ],
        )

        normalized = normalize_visual_crossing_forecast(payload)
        self.assertEqual(normalized["provider"], "Visual Crossing")
        by_hour = normalized["by_hour"]

        h0 = by_hour[datetime.fromtimestamp(t0, tz=timezone.utc).isoformat()]
        self.assertEqual(h0["wind_speed_mph"], 18.0)
        self.assertEqual(h0["rain_in_hr"], 0.30)
        self.assertEqual(h0["snowfall_in_hr"], 0.0)

        h1 = by_hour[datetime.fromtimestamp(t0 + 3600, tz=timezone.utc).isoformat()]
        self.assertEqual(h1["rain_in_hr"], 0.0)
        self.assertEqual(h1["snowfall_in_hr"], 2.0)

        h2 = by_hour[datetime.fromtimestamp(t0 + 7200, tz=timezone.utc).isoformat()]
        self.assertIsNone(h2["rain_in_hr"])
        self.assertEqual(h2["snowfall_in_hr"], 1.5)

        h3 = by_hour[datetime.fromtimestamp(t0 + 10800, tz=timezone.utc).isoformat()]
        self.assertIsNone(h3["rain_in_hr"])
        self.assertIsNone(h3["snowfall_in_hr"])

        h4 = by_hour[datetime.fromtimestamp(t0 + 14400, tz=timezone.utc).isoformat()]
        self.assertEqual(h4["rain_in_hr"], 0.0)

    @patch("requests.get")
    def test_primary_success_does_not_call_fallback_and_marks_open_meteo(self, mock_get):
        om_calls = []
        vc_calls = []

        def router(url, **kwargs):
            if "open-meteo.com" in url:
                om_calls.append(url)
                return Mock(
                    status_code=200,
                    json=Mock(return_value=_om_payload(41.88, -87.63, ["2026-12-19T14:00", "2026-12-19T15:00"])),
                )
            vc_calls.append(url)
            raise AssertionError("Fallback should not be called when primary succeeds")

        mock_get.side_effect = router
        cp = {"latitude": 41.88, "longitude": -87.63, "_eta_utc": datetime(2026, 12, 19, 14, 20, tzinfo=timezone.utc)}
        meta = attach_weather_to_checkpoints([({}, [cp], [])])

        self.assertEqual(len(om_calls), 1)
        self.assertEqual(len(vc_calls), 0)
        self.assertEqual(cp["weather"]["source"], "Open-Meteo")
        self.assertEqual(meta["weather_sources"], ["Open-Meteo"])
        self.assertFalse(meta["fallback_used"])

    @patch("requests.get")
    def test_primary_429_triggers_fallback_respects_cooldown_and_caches(self, mock_get):
        om_calls = []
        vc_calls = []
        t0 = int(datetime(2026, 12, 19, 14, 0, tzinfo=timezone.utc).timestamp())

        def router(url, **kwargs):
            if "open-meteo.com" in url:
                om_calls.append(url)
                return Mock(
                    status_code=429,
                    headers={"Retry-After": "120"},
                    json=Mock(return_value={"error": True, "reason": "Daily limit exceeded"}),
                )
            vc_calls.append(url)
            if "39.77,-86.16" in url:
                return Mock(
                    status_code=200,
                    json=Mock(
                        return_value=_vc_payload(
                            39.77,
                            -86.16,
                            [{"datetimeEpoch": t0, "windspeed": 10.0, "precip": 0.0, "preciptype": None, "snow": 0.0}],
                        )
                    ),
                )
            return Mock(
                status_code=200,
                json=Mock(
                    return_value=_vc_payload(
                        41.88,
                        -87.63,
                        [
                            {"datetimeEpoch": t0, "windspeed": 26.0, "precip": 0.0, "preciptype": None, "snow": 0.0},
                            {"datetimeEpoch": t0 + 3600, "windspeed": 14.0, "precip": 0.25, "preciptype": ["rain"], "snow": 0.0},
                        ],
                    )
                ),
            )

        mock_get.side_effect = router

        # ETA 14:20 UTC -> nearest wind hour 14:00 (26 mph), preceding precip hour 15:00 (0.25 in/hr)
        cp = {"latitude": 41.88, "longitude": -87.63, "_eta_utc": datetime(2026, 12, 19, 14, 20, tzinfo=timezone.utc)}
        meta = attach_weather_to_checkpoints([({}, [cp], [])])

        self.assertEqual(len(om_calls), 1)
        self.assertEqual(len(vc_calls), 1)
        self.assertEqual(cp["weather"]["source"], "Visual Crossing")
        self.assertEqual(cp["weather"]["wind_speed_mph"], 26.0)
        self.assertEqual(cp["weather"]["rain_in_hr"], 0.25)
        self.assertTrue(meta["fallback_used"])
        self.assertEqual(meta["weather_sources"], ["Visual Crossing"])

        # Same coordinate hits cache with zero upstream calls
        forecasts, calls = fetch_hourly_forecasts([(41.88, -87.63)], forecast_days=3)
        self.assertEqual(calls, 0)
        self.assertEqual(forecasts[(41.88, -87.63)]["provider"], "Visual Crossing")

        # Uncached coordinate skips Open-Meteo during its 120s cooldown and goes straight to Visual Crossing
        forecasts2, calls2 = fetch_hourly_forecasts([(39.77, -86.16)], forecast_days=3)
        self.assertEqual(calls2, 1)
        self.assertEqual(len(om_calls), 1)
        self.assertEqual(len(vc_calls), 2)
        self.assertEqual(forecasts2[(39.77, -86.16)]["provider"], "Visual Crossing")

    @patch("routing_api.services.weather.time.sleep", return_value=None)
    @patch("requests.get")
    def test_primary_timeout_triggers_fallback(self, mock_get, _sleep):
        t0 = int(datetime(2026, 12, 19, 14, 0, tzinfo=timezone.utc).timestamp())

        def router(url, **kwargs):
            if "open-meteo.com" in url:
                raise requests.Timeout("open-meteo timed out")
            return Mock(
                status_code=200,
                json=Mock(
                    return_value=_vc_payload(
                        41.88,
                        -87.63,
                        [{"datetimeEpoch": t0, "windspeed": 15.0, "precip": 0.0, "preciptype": None, "snow": 0.0}],
                    )
                ),
            )

        mock_get.side_effect = router
        forecasts, calls = fetch_hourly_forecasts([(41.88, -87.63)], forecast_days=3)
        self.assertEqual(calls, 1)
        self.assertEqual(forecasts[(41.88, -87.63)]["provider"], "Visual Crossing")

    @patch("requests.get")
    def test_mixed_providers_preserve_individual_checkpoint_sources(self, mock_get):
        t0_dt = datetime(2026, 12, 19, 14, 0, tzinfo=timezone.utc)
        t0 = int(t0_dt.timestamp())
        coords = [(round(40.0 + i * 0.02, 3), -86.0) for i in range(41)]
        om_batch_count = 0

        def router(url, *, params=None, **kwargs):
            nonlocal om_batch_count
            if "open-meteo.com" in url:
                om_batch_count += 1
                if om_batch_count == 1:
                    return Mock(
                        status_code=200,
                        json=Mock(return_value=[_om_payload(lat, lon, ["2026-12-19T14:00"]) for lat, lon in coords[:40]]),
                    )
                return Mock(status_code=429, headers={"Retry-After": "60"}, json=Mock(return_value={"error": True}))
            return Mock(
                status_code=200,
                json=Mock(
                    return_value=_vc_payload(
                        coords[40][0],
                        coords[40][1],
                        [{"datetimeEpoch": t0, "windspeed": 19.0, "precip": 0.0, "preciptype": None, "snow": 0.0}],
                    )
                ),
            )

        mock_get.side_effect = router
        cps = [{"latitude": lat, "longitude": lon, "_eta_utc": t0_dt} for lat, lon in coords]
        meta = attach_weather_to_checkpoints([({}, cps, [])])

        self.assertEqual(cps[0]["weather"]["source"], "Open-Meteo")
        self.assertEqual(cps[40]["weather"]["source"], "Visual Crossing")
        self.assertEqual(meta["weather_sources"], ["Open-Meteo", "Visual Crossing"])
        self.assertTrue(meta["fallback_used"])
        self.assertEqual(meta["open_meteo_api_calls"], 1)
        self.assertEqual(meta["visual_crossing_api_calls"], 1)

    @patch("requests.get")
    def test_both_providers_rate_limited_returns_429_without_leaking_key(self, mock_get):
        om_calls = []
        vc_calls = []

        def router(url, **kwargs):
            if "open-meteo.com" in url:
                om_calls.append(url)
                return Mock(
                    status_code=429,
                    headers={"Retry-After": "300"},
                    json=Mock(return_value={"error": True, "reason": "Daily limit"}),
                )
            vc_calls.append(url)
            return Mock(status_code=429, headers={"Retry-After": "90"})

        mock_get.side_effect = router
        with self.assertRaises(UpstreamRateLimitError) as exc:
            fetch_hourly_forecasts([(41.88, -87.63)], forecast_days=3)
        self.assertEqual(exc.exception.retry_after, 90)
        self.assertNotIn("vc-secret-test-key", str(exc.exception))

        # Subsequent call during Visual Crossing cooldown skips both providers cleanly
        with self.assertRaises(UpstreamRateLimitError):
            fetch_hourly_forecasts([(39.77, -86.16)], forecast_days=3)
        self.assertEqual(len(om_calls), 1)
        self.assertEqual(len(vc_calls), 1)

    @override_settings(
        TOMTOM_API_KEY="test-tomtom-key",
        VISUAL_CROSSING_API_KEY="vc-secret-test-key",
        UPSTASH_REDIS_REST_URL="https://quota.example.invalid",
        UPSTASH_REDIS_REST_TOKEN="test-redis-token",
        UPSTREAM_QUOTA_LIMITS={
            "tomtom-routing": (5, 10, 20),
            "tomtom-geocoding": (5, 10, 20),
            "open-meteo": (50, 100, 200),
            "visual-crossing": (2, 5, 10),
        },
    )
    def test_visual_crossing_quota_and_plan_recommendation_with_failover(self):
        redis_server = fakeredis.FakeServer()

        def fake_redis_rest(url, *, json, headers, timeout, allow_redirects):
            with fakeredis.FakeRedis(server=redis_server) as worker:
                result = worker.execute_command(*json)
            return Mock(status_code=200, json=Mock(return_value={"result": result}))

        departure = (dj_tz.now() + timedelta(hours=2)).replace(minute=0, second=0, microsecond=0)
        epoch0 = int(departure.timestamp())
        p0 = {"latitude": 41.88, "longitude": -87.63}
        p1 = {"latitude": 42.60, "longitude": -87.63}
        r1 = _build_mock_route(40000, 2400, (departure + timedelta(minutes=40)).isoformat())
        r1["legs"] = [{"points": [p0, p1]}]
        r1.pop("guidance")
        # 90 km (~55.9 miles) with 50-mile interval generates an intermediate checkpoint at ~42.20, -87.90
        r2 = _build_mock_route(90000, 3600, (departure + timedelta(minutes=60)).isoformat())
        r2["legs"] = [{"points": [p0, {"latitude": 42.20, "longitude": -87.90}, p1]}]
        r2.pop("guidance")

        def fake_get(url, *, params=None, **kwargs):
            if "/calculateRoute/" in url:
                return Mock(status_code=200, json=Mock(return_value={"routes": [r1, r2]}))
            if "open-meteo.com" in url:
                return Mock(
                    status_code=429,
                    headers={"Retry-After": "120"},
                    json=Mock(return_value={"error": True, "reason": "Daily limit"}),
                )
            # Visual Crossing: route-2 midpoint has High wind (38 mph), route-1 has Low wind (10 mph)
            is_alt_mid = "42.2" in url or "42.3" in url or "42.4" in url or "-87.8" in url or "-87.9" in url
            hours = [
                {
                    "datetimeEpoch": epoch0 + h * 3600,
                    "windspeed": 38.0 if is_alt_mid else 10.0,
                    "precip": 0.0,
                    "preciptype": None,
                    "snow": 0.0,
                }
                for h in range(49)
            ]
            return Mock(status_code=200, json=Mock(return_value=_vc_payload(41.88, -87.63, hours)))

        with (
            patch("routing_api.services.quota.requests.post", side_effect=fake_redis_rest),
            patch("requests.get", side_effect=fake_get),
        ):
            client = APIClient(REMOTE_ADDR="192.0.2.77")
            # Plan request needs 3 unique coords, but visual-crossing minute limit is 2 -> 429 on 3rd
            plan_over_vc_quota = client.post(
                "/api/plan/",
                {
                    "origin": {"name": "Origin", **p0},
                    "destination": {"name": "Dest", **p1},
                    "departure_time": departure.isoformat(),
                    "load_weight_lbs": 35000,
                    "checkpoint_interval_miles": 50,
                },
                format="json",
            )
            self.assertEqual(plan_over_vc_quota.status_code, 429)
            self.assertNotIn("vc-secret-test-key", plan_over_vc_quota.content.decode())

            with override_settings(
                UPSTREAM_QUOTA_LIMITS={
                    "tomtom-routing": (5, 10, 20),
                    "tomtom-geocoding": (5, 10, 20),
                    "open-meteo": (50, 100, 200),
                    "visual-crossing": (10, 20, 30),
                }
            ):
                clear_weather_cache()
                plan_ok = client.post(
                    "/api/plan/",
                    {
                        "origin": {"name": "Origin", **p0},
                        "destination": {"name": "Dest", **p1},
                        "departure_time": departure.isoformat(),
                        "load_weight_lbs": 35000,
                        "checkpoint_interval_miles": 50,
                    },
                    format="json",
                )
                self.assertEqual(plan_ok.status_code, 200)
                data = plan_ok.json()
                self.assertEqual(data["recommended_route_id"], "route-1")
                self.assertTrue(data["metadata"]["fallback_used"])
                self.assertEqual(data["metadata"]["weather_sources"], ["Visual Crossing"])
                self.assertEqual(data["routes"][0]["checkpoints"][0]["weather"]["source"], "Visual Crossing")

                with fakeredis.FakeRedis(server=redis_server) as check_redis:
                    vc_60 = int(check_redis.get("weather-truck-routing:quota:{visual-crossing}:60") or 0)
                    om_60 = int(check_redis.get("weather-truck-routing:quota:{open-meteo}:60") or 0)
                    self.assertGreaterEqual(vc_60, 3)
                    self.assertGreater(om_60, 0)
                    self.assertEqual(
                        [int(check_redis.get(f"weather-truck-routing:quota:{{visual-crossing}}:{w}") or 0) for w in WINDOW_SECONDS],
                        [vc_60, vc_60, vc_60],
                    )

    @patch("requests.get")
    def test_corridor_forecast_failover_returns_49_frames_and_visual_crossing_source(self, mock_get):
        ref = (dj_tz.now() + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
        epoch0 = int(ref.timestamp())
        hours = [
            {
                "datetimeEpoch": epoch0 + h * 3600,
                "windspeed": 12.0 + h * 0.2,
                "precip": 0.0,
                "preciptype": None,
                "snow": 0.0,
            }
            for h in range(52)
        ]

        def router(url, **kwargs):
            if "open-meteo.com" in url:
                return Mock(
                    status_code=429,
                    headers={"Retry-After": "120"},
                    json=Mock(return_value={"error": True, "reason": "Daily limit"}),
                )
            return Mock(status_code=200, json=Mock(return_value=_vc_payload(41.88, -87.63, hours)))

        mock_get.side_effect = router
        client = APIClient(REMOTE_ADDR="192.0.2.78")
        resp = client.post(
            "/api/forecast/corridor/",
            {
                "reference_time": ref.isoformat(),
                "routes": [{"route_id": "route-1", "coordinates": [[-87.63, 41.88], [-87.50, 41.95]]}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(len(data["timestamps"]), 49)
        self.assertEqual(data["source"], "Visual Crossing Timeline Weather API")
        self.assertTrue(data["metadata"]["fallback_used"])
        self.assertEqual(data["metadata"]["weather_sources"], ["Visual Crossing"])
        self.assertEqual(data["cells"][0]["source"], "Visual Crossing")
        self.assertTrue(data["availability"]["complete"])
