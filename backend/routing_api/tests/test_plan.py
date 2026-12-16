"""Automated tests for route aggregation, ranking, recommendation, and POST /api/plan/."""

from datetime import timedelta
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from routing_api.services.recommendation import rank_and_recommend_routes


def _make_evaluated_route(
    route_id: str,
    severe_miles: float,
    high_miles: float,
    avg_risk: float,
    duration_s: int,
    no_travel_miles: float = 0.0,
    coverage_complete: bool = True,
) -> dict:
    return {
        "route_id": route_id,
        "checkpoints": [
            {"risk": {"risk_level": "No Travel" if no_travel_miles > 0 else "Low"}}
        ],
        "summary": {
            "route_id": route_id,
            "severe_risk_miles": severe_miles,
            "high_risk_miles": high_miles,
            "no_travel_miles": no_travel_miles,
            "distance_weighted_average_risk": avg_risk,
            "total_duration_seconds": duration_s,
            "duration_formatted": f"{duration_s // 3600}h {(duration_s % 3600) // 60}m",
            "weather_coverage_complete": coverage_complete,
        },
    }


class RecommendationRankingTests(SimpleTestCase):
    def test_severe_miles_take_priority_over_high_miles(self):
        r1 = _make_evaluated_route("route-1", severe_miles=10.0, high_miles=0.0, avg_risk=0.5, duration_s=3600)
        r2 = _make_evaluated_route("route-2", severe_miles=0.0, high_miles=50.0, avg_risk=1.5, duration_s=7200)
        res = rank_and_recommend_routes([r1, r2])
        self.assertEqual(res["recommended_route_id"], "route-2")

    def test_high_miles_take_priority_over_average_risk(self):
        r1 = _make_evaluated_route("route-1", severe_miles=0.0, high_miles=20.0, avg_risk=0.2, duration_s=3600)
        r2 = _make_evaluated_route("route-2", severe_miles=0.0, high_miles=5.0, avg_risk=0.9, duration_s=7200)
        res = rank_and_recommend_routes([r1, r2])
        self.assertEqual(res["recommended_route_id"], "route-2")

    def test_average_risk_precedes_travel_time_even_at_close_values(self):
        faster = _make_evaluated_route("faster", 0, 10, 0.95004, 3600)
        lower_risk = _make_evaluated_route("lower-risk", 0, 10, 0.95001, 7200)
        self.assertEqual(
            rank_and_recommend_routes([faster, lower_risk])["recommended_route_id"], "lower-risk"
        )

    def test_all_no_travel_routes_are_excluded(self):
        routes = [
            _make_evaluated_route(route_id, 0, 0, 4, seconds, no_travel_miles=10)
            for route_id, seconds in (("faster", 3600), ("slower", 7200))
        ]
        result = rank_and_recommend_routes(routes)
        self.assertIsNone(result["recommended_route_id"])
        self.assertTrue(all(not route["eligible"] for route in result["rankings"]))

    def test_travel_time_is_final_tie_breaker(self):
        r1 = _make_evaluated_route("route-1", severe_miles=0.0, high_miles=10.0, avg_risk=0.5, duration_s=5000)
        r2 = _make_evaluated_route("route-2", severe_miles=0.0, high_miles=10.0, avg_risk=0.5, duration_s=4000)
        res = rank_and_recommend_routes([r1, r2])
        self.assertEqual(res["recommended_route_id"], "route-2")

    def test_unsafe_and_incomplete_routes_excluded_and_all_unsafe_returns_none(self):
        unsafe = _make_evaluated_route("route-1", 0.0, 0.0, 1.0, 3000, no_travel_miles=10.0)
        incomplete = _make_evaluated_route("route-2", 0.0, 0.0, 0.0, 4000, coverage_complete=False)
        safe = _make_evaluated_route("route-3", 0.0, 5.0, 0.4, 5000)

        res = rank_and_recommend_routes([unsafe, incomplete, safe])
        self.assertEqual(res["recommended_route_id"], "route-3")

        res_none = rank_and_recommend_routes([unsafe, incomplete])
        self.assertIsNone(res_none["recommended_route_id"])
        self.assertIn("No route is eligible", res_none["recommendation_explanation"])


@override_settings(TOMTOM_API_KEY="mock-secret-key-xyz")
class PlanEndpointIntegrationTests(SimpleTestCase):
    def setUp(self):
        self.client = APIClient()
        self.future_dep = (timezone.now() + timedelta(hours=2)).isoformat()

    @patch("routing_api.views.attach_weather_to_checkpoints")
    @patch("routing_api.views.calculate_truck_routes")
    def test_plan_endpoint_aggregates_segment_miles_and_recommends_route(
        self, mock_routes, mock_attach_weather
    ):
        mock_routes.return_value = {
            "requested_route_count": 3,
            "returned_route_count": 2,
            "message": "TomTom returned 2 genuine route(s) instead of 3.",
            "routes": [
                {
                    "route_id": "route-1",
                    "is_primary": True,
                    "distance_miles": 50.0,
                    "distance_meters": 80467,
                    "duration_seconds": 3600,
                    "duration_formatted": "1h 0m",
                    "departure_time": self.future_dep,
                    "estimated_arrival_time": self.future_dep,
                    "geometry": {
                        "type": "LineString",
                        "coordinates": [[-87.6298, 41.8781], [-87.6298, 42.6027]],
                    },
                    "progress_points": [],
                },
                {
                    "route_id": "route-2",
                    "is_primary": False,
                    "distance_miles": 55.0,
                    "distance_meters": 88514,
                    "duration_seconds": 4000,
                    "duration_formatted": "1h 7m",
                    "departure_time": self.future_dep,
                    "estimated_arrival_time": self.future_dep,
                    "geometry": {
                        "type": "LineString",
                        "coordinates": [[-87.6298, 41.8781], [-87.6298, 42.6752]],
                    },
                    "progress_points": [],
                },
            ],
        }

        def _fake_attach(routes_with_checkpoints):
            # route-1 gets High wind (38 mph) at cp-2; route-2 gets Low wind everywhere
            for route, cps, _ in routes_with_checkpoints:
                for idx, cp in enumerate(cps):
                    wind = 38.0 if (route["route_id"] == "route-1" and idx == 1) else 12.0
                    cp["weather"] = {
                        "available": True,
                        "matched_wind_hour_utc": "2026-12-17T14:00:00+00:00",
                        "matched_precip_hour_utc": "2026-12-17T14:00:00+00:00",
                        "wind_speed_mph": wind,
                        "rain_in_hr": 0.0,
                        "snowfall_in_hr": 0.0,
                        "missing_fields": [],
                    }
            return {"unique_coordinates_queried": 4, "weather_api_calls": 1, "forecast_days_requested": 3}

        mock_attach_weather.side_effect = _fake_attach

        payload = {
            "origin": {"name": "Origin", "latitude": 41.8781, "longitude": -87.6298},
            "destination": {"name": "Dest", "latitude": 42.6027, "longitude": -87.6298},
            "departure_time": self.future_dep,
            "load_weight_lbs": 20000,
            "checkpoint_interval_miles": 25,
        }
        response = self.client.post("/api/plan/", payload, format="json")
        self.assertEqual(response.status_code, 200)
        data = response.json()

        self.assertEqual(data["recommended_route_id"], "route-2")
        self.assertEqual(data["returned_route_count"], 2)

        from routing_api.services.checkpoints import METERS_PER_MILE

        for route, meters in zip(data["routes"], (80467, 88514)):
            self.assertAlmostEqual(sum(s["distance_miles"] for s in route["segments"]), meters / METERS_PER_MILE)
        self.assertAlmostEqual(data["route_summaries"][0]["distance_weighted_average_risk"], 2.0)
        self.assertAlmostEqual(data["route_summaries"][1]["distance_weighted_average_risk"], 0.0)

        # Verify sum of risk-category miles equals total distance
        for s in data["route_summaries"]:
            bucket_sum = (
                s["low_risk_miles"]
                + s["moderate_risk_miles"]
                + s["high_risk_miles"]
                + s["severe_risk_miles"]
                + s["no_travel_miles"]
                + s["unknown_risk_miles"]
            )
            self.assertAlmostEqual(bucket_sum, s["total_distance_miles"], places=1)
