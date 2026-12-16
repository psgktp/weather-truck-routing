from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import Mock, call, patch

import fakeredis
import requests
from django.test import SimpleTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from routing_api.exceptions import QuotaExceededError, UpstreamRateLimitError
from routing_api.services.quota import WINDOW_SECONDS, reserve_upstream_quota
from routing_api.services.weather import _request_open_meteo_batch, clear_weather_cache, fetch_hourly_forecasts
from routing_api.tests.test_corridor_forecast import _build_49h_open_meteo_entry
from routing_api.tests.test_routes import _build_mock_route


@override_settings(
    TOMTOM_API_KEY="test-tomtom-key",
    UPSTASH_REDIS_REST_URL="https://quota.example.invalid",
    UPSTASH_REDIS_REST_TOKEN="test-redis-token",
    UPSTREAM_QUOTA_LIMITS={
        "tomtom-routing": (5, 10, 20),
        "tomtom-geocoding": (3, 6, 9),
        "open-meteo": (10, 20, 30),
    },
)
class QuotaTests(SimpleTestCase):
    def setUp(self):
        self.redis_server = fakeredis.FakeServer()
        self.redis = fakeredis.FakeRedis(server=self.redis_server)
        self.addCleanup(clear_weather_cache)
        self.post = self.enterContext(patch(
            "routing_api.services.quota.requests.post", side_effect=self.redis_rest
        ))

    def redis_rest(self, url, *, json, headers, timeout, allow_redirects):
        self.assertEqual(url, "https://quota.example.invalid")
        self.assertEqual(headers["Authorization"], "Bearer test-redis-token")
        self.assertFalse(allow_redirects)
        # Separate clients emulate independent workers sharing one Redis database.
        with fakeredis.FakeRedis(server=self.redis_server) as worker:
            result = worker.execute_command(*json)
        return Mock(status_code=200, json=Mock(return_value={"result": result}))

    def usage(self, provider, seconds):
        key = f"weather-truck-routing:quota:{{{provider}}}:{seconds}"
        return int(self.redis.get(key) or 0)

    def test_denied_reservation_leaves_all_windows_unchanged(self):
        reserve_upstream_quota("open-meteo", 9)
        with self.assertRaises(QuotaExceededError) as exc:
            reserve_upstream_quota("open-meteo", 2)
        self.assertGreater(exc.exception.retry_after, 0)
        self.assertEqual([self.usage("open-meteo", seconds) for seconds in WINDOW_SECONDS], [9, 9, 9])
        self.assertGreater(self.redis.ttl("weather-truck-routing:quota:{open-meteo}:60"), 0)
        reserve_upstream_quota("open-meteo")
        reserve_upstream_quota("tomtom-routing")
        reserve_upstream_quota("tomtom-geocoding")
        self.assertEqual(self.usage("open-meteo", 60), 10)
        self.assertEqual(self.usage("tomtom-routing", 60), 1)
        self.assertEqual(self.usage("tomtom-geocoding", 60), 1)

    def test_daily_exhaustion_blocks_even_with_capacity_in_shorter_windows(self):
        self.redis.set("weather-truck-routing:quota:{open-meteo}:86400", 30, ex=1200)
        with self.assertRaises(QuotaExceededError) as exc:
            reserve_upstream_quota("open-meteo")
        self.assertGreater(exc.exception.retry_after, 60)
        self.assertEqual(self.usage("open-meteo", 60), 0)

    def test_simultaneous_workers_cannot_exceed_budget(self):
        ready = Barrier(12, timeout=5)

        def reserve():
            ready.wait()
            try:
                reserve_upstream_quota("open-meteo", 3)
            except QuotaExceededError:
                return 0
            return 1

        with ThreadPoolExecutor(max_workers=12) as executor:
            outcomes = list(executor.map(lambda _: reserve(), range(12)))
        self.assertEqual(sum(outcomes), 3)
        self.assertEqual([self.usage("open-meteo", seconds) for seconds in WINDOW_SECONDS], [9, 9, 9])

    @patch("routing_api.services.geocoding.requests.get")
    def test_endpoint_returns_429_and_retry_after_before_provider_call(self, get):
        reserve_upstream_quota("tomtom-geocoding", 3)
        response = APIClient(REMOTE_ADDR="192.0.2.40").get("/api/geocode/", {"q": "Chicago"})
        self.assertEqual(response.status_code, 429)
        self.assertGreater(int(response["Retry-After"]), 0)
        self.assertEqual(response.json()["error"], "upstream_quota_exhausted")
        self.assertIn("TomTom Geocoding", response.json()["message"])
        get.assert_not_called()

    @override_settings(DJANGO_PRODUCTION=True)
    @patch("routing_api.services.geocoding.requests.get")
    def test_quota_store_timeout_returns_safe_503_without_retry_or_provider_call(self, get):
        self.post.side_effect = requests.Timeout("test-redis-token")
        response = APIClient(REMOTE_ADDR="192.0.2.41").get("/api/geocode/", {"q": "Chicago"})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"], "upstream_quota_unavailable")
        self.assertNotContains(response, "test-redis-token", status_code=503)
        self.post.assert_called_once()
        get.assert_not_called()

    @patch("routing_api.services.weather.time.sleep")
    @patch("routing_api.services.weather.requests.get")
    def test_weather_charges_each_coordinate_on_initial_request_and_retries(self, get, sleep):
        success = Mock(status_code=200, json=Mock(return_value=[{}, {}]))
        get.side_effect = [requests.Timeout, Mock(status_code=502), success]
        _request_open_meteo_batch([(40, -85), (42, -86)], 14)
        self.assertEqual(self.usage("open-meteo", 60), 6)
        self.assertEqual(sleep.call_args_list, [call(0.3), call(0.6)])

        with self.assertRaises(QuotaExceededError):
            get.side_effect = [Mock(status_code=502)]
            _request_open_meteo_batch([(40, -85), (42, -86)], 16)
        self.assertEqual(self.usage("open-meteo", 60), 10)
        self.assertEqual(get.call_count, 4)

    @patch("routing_api.services.weather.requests.get")
    def test_weather_upstream_429_stops_retries(self, get):
        get.return_value = Mock(status_code=429)
        with self.assertRaises(UpstreamRateLimitError):
            _request_open_meteo_batch([(40, -85)], 3)
        get.assert_called_once()
        self.assertEqual(self.usage("open-meteo", 60), 1)

    @patch("routing_api.services.weather.requests.get")
    def test_weather_cache_hit_does_not_consume_quota(self, get):
        clear_weather_cache()
        get.return_value = Mock(status_code=200, json=Mock(return_value={
            "hourly": {"time": ["2026-12-17T08:00"]},
            "hourly_units": {},
        }))
        fetch_hourly_forecasts([(40, -85), (40, -85)])
        fetch_hourly_forecasts([(40, -85)])
        get.assert_called_once()
        self.post.assert_called_once()

    @override_settings(
        DJANGO_PRODUCTION=True,
        SECURE_SSL_REDIRECT=True,
        SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"),
        UPSTREAM_QUOTA_LIMITS={
            "tomtom-routing": (12, 60, 150),
            "tomtom-geocoding": (45, 140, 350),
            "open-meteo": (160, 700, 2200),
        },
    )
    @patch("requests.get")
    def test_all_endpoints_behind_https_proxy_with_quota_enforced(self, get):
        clear_weather_cache()
        departure = (timezone.now() + timedelta(hours=2)).replace(minute=0, second=0, microsecond=0)
        points = [
            {"latitude": 41.88, "longitude": -87.63},
            {"latitude": 42.02, "longitude": -87.70},
        ]
        route = _build_mock_route(17000, 900, (departure + timedelta(minutes=15)).isoformat())
        route["legs"] = [{"points": points}]
        route.pop("guidance")

        def upstream(url, *, params, **kwargs):
            if "/geocode/" in url:
                self.assertEqual(self.usage("tomtom-geocoding", 60), 1)
                data = {"results": []}
            elif "/calculateRoute/" in url:
                self.assertGreater(self.usage("tomtom-routing", 60), 0)
                data = {"routes": [route]}
            else:
                coordinates = zip(params["latitude"].split(","), params["longitude"].split(","), strict=True)
                locations = [
                    _build_49h_open_meteo_entry(float(lat), float(lon), departure)
                    for lat, lon in coordinates
                ]
                self.assertGreaterEqual(self.usage("open-meteo", 60), len(locations))
                data = locations[0] if len(locations) == 1 else locations
            return Mock(status_code=200, json=Mock(return_value=data))

        get.side_effect = upstream
        client = APIClient(REMOTE_ADDR="192.0.2.42", HTTP_X_FORWARDED_PROTO="https")
        payload = {
            "origin": {"name": "Origin", **points[0]},
            "destination": {"name": "Destination", **points[1]},
            "departure_time": departure.isoformat(),
            "load_weight_lbs": 30000,
            "checkpoint_interval_miles": 25,
        }
        self.assertEqual(client.get("/api/health/").status_code, 200)
        self.assertEqual(client.get("/api/geocode/", {"q": "Chicago"}).status_code, 200)
        routes = client.post("/api/routes/", payload, format="json")
        self.assertEqual(routes.status_code, 200)
        plan = client.post("/api/plan/", payload, format="json")
        self.assertEqual(plan.status_code, 200)
        self.assertEqual(plan.json()["recommended_route_id"], "route-1")
        geometry = routes.json()["routes"][0]["geometry"]["coordinates"]
        forecast = client.post("/api/forecast/corridor/", {
            "reference_time": departure.isoformat(),
            "routes": [{"route_id": "route-1", "coordinates": geometry}],
        }, format="json")
        self.assertEqual(forecast.status_code, 200)
        self.assertEqual(len(forecast.json()["timestamps"]), 49)
        self.assertEqual(self.usage("tomtom-routing", 60), 2)

    @override_settings(DJANGO_PRODUCTION=False, UPSTASH_REDIS_REST_URL="", UPSTASH_REDIS_REST_TOKEN="")
    def test_local_mode_without_credentials_does_not_contact_redis(self):
        reserve_upstream_quota("tomtom-routing")
        self.post.assert_not_called()
