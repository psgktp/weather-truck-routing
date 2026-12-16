from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings
from rest_framework.test import APIClient

from routing_api.exceptions import UnexpectedUpstreamResponseError
from routing_api.services.recommendation import evaluate_and_aggregate_route
from routing_api.services.weather import _ceil_hour_utc, _nearest_hour_utc, _normalize_location_forecast
from routing_api.serializers import LocationPointSerializer


class ReviewRegressions(SimpleTestCase):
    def test_non_finite_location_is_rejected(self):
        self.assertFalse(LocationPointSerializer(data={
            "name": "Origin", "latitude": "NaN", "longitude": 0
        }).is_valid())

    @override_settings(DATA_UPLOAD_MAX_MEMORY_SIZE=32)
    def test_large_json_is_rejected_before_provider_access(self):
        response = APIClient(REMOTE_ADDR="192.0.2.10").post(
            "/api/plan/", {"unused": "x" * 100}, format="json"
        )
        self.assertEqual(response.status_code, 413)

    @patch("routing_api.views.calculate_truck_routes")
    def test_plan_throttle_prevents_additional_provider_access(self, provider):
        client = APIClient(REMOTE_ADDR="192.0.2.11")
        for _ in range(5):
            self.assertEqual(client.post("/api/plan/", {}, format="json").status_code, 400)
        response = client.post("/api/plan/", {}, format="json", HTTP_X_FORWARDED_FOR="192.0.2.12")
        self.assertEqual(response.status_code, 429)
        self.assertIn("Retry-After", response)
        provider.assert_not_called()

    def test_hour_matching_uses_utc_even_with_half_hour_offset(self):
        eta = datetime(2026, 12, 17, 8, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))
        self.assertEqual(_ceil_hour_utc(eta).hour, 3)
        self.assertEqual(_nearest_hour_utc(eta).hour, 3)

    def test_provider_normalization_does_not_round_across_thresholds(self):
        normalized = _normalize_location_forecast({
            "hourly_units": {"wind_speed_10m": "mph", "rain": "inch", "showers": "inch", "snowfall": "inch"},
            "hourly": {"time": ["2026-12-17T08:00"], "wind_speed_10m": [54.999],
                       "rain": [1.00001], "showers": [0], "snowfall": [3.00001]},
        })
        hour = normalized["by_hour"]["2026-12-17T08:00:00+00:00"]
        self.assertEqual(hour["wind_speed_mph"], 54.999)
        self.assertGreater(hour["rain_in_hr"], 1)
        self.assertGreater(hour["snowfall_in_hr"], 3)

    def test_malformed_weather_timestamp_is_a_provider_error(self):
        with self.assertRaises(UnexpectedUpstreamResponseError):
            _normalize_location_forecast({"hourly": {"time": ["bad"]}, "hourly_units": {}})

    def test_average_uses_exact_segment_weights_and_partial_no_travel_stays_visible(self):
        route = dict(route_id="test", is_primary=True, distance_miles=10, duration_seconds=600,
                     duration_formatted="10m", departure_time="", estimated_arrival_time="", geometry={})
        checkpoints = [
            {"checkpoint_id": str(i), "weather": {"available": True, "wind_speed_mph": wind,
                                                  "rain_in_hr": 0, "snowfall_in_hr": 0}}
            for i, wind in enumerate([0, 0, 45])
        ]
        segments = [
            {"segment_index": i, "start_checkpoint_id": str(i), "end_checkpoint_id": str(i + 1),
             "distance_miles": round(miles, 2), "_distance_miles": miles, "geometry": {}}
            for i, miles in enumerate([9.998, 0.002])
        ]
        result = evaluate_and_aggregate_route(route, checkpoints, segments, 0)
        self.assertAlmostEqual(result["summary"]["distance_weighted_average_risk"], 0.0006)
        self.assertAlmostEqual(sum(s["distance_miles"] for s in result["segments"]), 10)

        checkpoints[-1]["weather"] = {"available": False, "wind_speed_mph": 55, "rain_in_hr": None}
        result = evaluate_and_aggregate_route(route, checkpoints, segments, 0)
        self.assertEqual(result["segments"][-1]["risk_level"], "No Travel")
        self.assertFalse(result["summary"]["weather_coverage_complete"])
