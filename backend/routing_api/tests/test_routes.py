"""Automated tests for POST /api/routes/."""

from datetime import timedelta
from unittest.mock import Mock, patch

import requests
from django.core.cache import cache
from django.test import SimpleTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient


def _build_mock_route(distance_m: int, duration_s: int, arrival: str) -> dict:
    return {
        "summary": {
            "lengthInMeters": distance_m,
            "travelTimeInSeconds": duration_s,
            "arrivalTime": arrival,
        },
        "legs": [
            {
                "points": [
                    {"latitude": 41.8832, "longitude": -87.6324},
                    {"latitude": 38.6270, "longitude": -90.1994 - (distance_m - 1609344) / 100000},
                    {"latitude": 32.7780, "longitude": -96.7962},
                ]
            }
        ],
        "guidance": {
            "instructions": [
                {
                    "routeOffsetInMeters": 0,
                    "travelTimeInSeconds": 0,
                    "point": {"latitude": 41.8832, "longitude": -87.6324},
                },
                {
                    "routeOffsetInMeters": distance_m // 2,
                    "travelTimeInSeconds": duration_s // 2,
                    "point": {"latitude": 38.6270, "longitude": -90.1994},
                },
                {
                    "routeOffsetInMeters": distance_m,
                    "travelTimeInSeconds": duration_s,
                    "point": {"latitude": 32.7780, "longitude": -96.7962},
                },
            ]
        },
    }


@override_settings(TOMTOM_API_KEY="mock-secret-key-xyz")
class RoutesEndpointTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.future_departure = (timezone.now() + timedelta(hours=2)).isoformat()
        self.valid_payload = {
            "origin": {"name": "Chicago, IL", "latitude": 41.8832, "longitude": -87.6324},
            "destination": {"name": "Dallas, TX", "latitude": 32.7780, "longitude": -96.7962},
            "departure_time": self.future_departure,
            "load_weight_lbs": 35000,
            "checkpoint_interval_miles": 25,
        }

    @patch("routing_api.services.routing.requests.get")
    def test_routes_success_with_three_genuine_routes(self, mock_get):
        mock_resp = Mock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "routes": [
                _build_mock_route(1609344, 54000, "2026-12-18T10:00:00+00:00"),
                _build_mock_route(1689811, 57600, "2026-12-18T11:00:00+00:00"),
                _build_mock_route(1770278, 61200, "2026-12-18T12:00:00+00:00"),
            ]
        }
        mock_get.return_value = mock_resp

        response = self.client.post("/api/routes/", self.valid_payload, format="json")
        self.assertEqual(response.status_code, 200)
        data = response.json()

        self.assertEqual(data["requested_route_count"], 3)
        self.assertEqual(data["returned_route_count"], 3)
        self.assertEqual(len(data["routes"]), 3)

        primary = data["routes"][0]
        self.assertEqual(primary["route_id"], "route-1")
        self.assertTrue(primary["is_primary"])
        self.assertEqual(primary["distance_miles"], 1000.0)
        self.assertEqual(primary["duration_seconds"], 54000)
        self.assertEqual(primary["geometry"]["type"], "LineString")
        self.assertEqual(primary["geometry"]["coordinates"][0], [-87.6324, 41.8832])
        self.assertEqual(len(primary["progress_points"]), 3)
        self.assertFalse(data["routes"][1]["is_primary"])

        # Verify truck mode and alternatives without fabricated tare weight
        _, kwargs = mock_get.call_args
        params = kwargs["params"]
        self.assertEqual(params["travelMode"], "truck")
        self.assertEqual(params["maxAlternatives"], 2)
        self.assertNotIn("vehicleWeight", params)
        self.assertTrue(kwargs["verify"])

    @patch("routing_api.services.routing.requests.get")
    def test_routes_fewer_than_three_reports_actual_count(self, mock_get):
        mock_resp = Mock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "routes": [
                _build_mock_route(1609344, 54000, "2026-12-18T10:00:00+00:00"),
                _build_mock_route(1689811, 57600, "2026-12-18T11:00:00+00:00"),
            ]
        }
        mock_get.return_value = mock_resp

        response = self.client.post("/api/routes/", self.valid_payload, format="json")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["returned_route_count"], 2)
        self.assertEqual(len(data["routes"]), 2)
        self.assertIn("2 genuine route(s)", data["message"])

    def test_invalid_coordinates_rejected(self):
        bad_payload = dict(self.valid_payload)
        bad_payload["origin"] = {"name": "Invalid", "latitude": 95.0, "longitude": -87.6}
        response = self.client.post("/api/routes/", bad_payload, format="json")
        self.assertEqual(response.status_code, 400)

    @patch("routing_api.services.routing.requests.get")
    def test_duplicate_geometry_does_not_count_as_an_alternative(self, mock_get):
        route = _build_mock_route(1609344, 54000, "2026-12-18T10:00:00+00:00")
        mock_get.return_value = Mock(status_code=200)
        mock_get.return_value.json.return_value = {"routes": [route, route, route]}
        response = self.client.post("/api/routes/", self.valid_payload, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["returned_route_count"], 1)

    def test_identical_origin_and_destination_rejected(self):
        bad_payload = dict(self.valid_payload)
        bad_payload["destination"] = dict(self.valid_payload["origin"])
        response = self.client.post("/api/routes/", bad_payload, format="json")
        self.assertEqual(response.status_code, 400)

    def test_invalid_or_past_departure_timestamp_rejected(self):
        # Past timestamp
        past_payload = dict(self.valid_payload)
        past_payload["departure_time"] = (timezone.now() - timedelta(hours=2)).isoformat()
        self.assertEqual(
            self.client.post("/api/routes/", past_payload, format="json").status_code,
            400,
        )

        # Naive timestamp without timezone
        naive_payload = dict(self.valid_payload)
        naive_payload["departure_time"] = "2027-01-15T10:00:00"
        self.assertEqual(
            self.client.post("/api/routes/", naive_payload, format="json").status_code,
            400,
        )

    def test_invalid_load_weight_rejected(self):
        for bad_weight in (-1, -500, 200000):
            bad_payload = dict(self.valid_payload, load_weight_lbs=bad_weight)
            response = self.client.post("/api/routes/", bad_payload, format="json")
            self.assertEqual(response.status_code, 400)

    @patch("routing_api.services.routing.requests.get")
    def test_zero_load_weight_allowed_for_empty_truck(self, mock_get):
        mock_resp = Mock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "routes": [
                _build_mock_route(1609344, 54000, "2026-12-18T10:00:00+00:00"),
            ]
        }
        mock_get.return_value = mock_resp

        empty_payload = dict(self.valid_payload, load_weight_lbs=0)
        response = self.client.post("/api/routes/", empty_payload, format="json")
        self.assertEqual(response.status_code, 200)

    def test_invalid_checkpoint_interval_rejected(self):
        for bad_interval in (5, 15, 100):
            bad_payload = dict(self.valid_payload, checkpoint_interval_miles=bad_interval)
            response = self.client.post("/api/routes/", bad_payload, format="json")
            self.assertEqual(response.status_code, 400)

    @patch("routing_api.services.routing.requests.get")
    def test_routing_timeout_returns_504(self, mock_get):
        mock_get.side_effect = requests.Timeout("timed out")
        response = self.client.post("/api/routes/", self.valid_payload, format="json")
        self.assertEqual(response.status_code, 504)
        self.assertEqual(response.json()["error"], "upstream_timeout")
        self.assertNotIn("mock-secret-key-xyz", response.content.decode())

    @patch("routing_api.services.routing.requests.get")
    def test_routing_external_failures_return_sanitized_errors(self, mock_get):
        for status_code, expected_status, expected_err in [
            (401, 502, "upstream_auth_error"),
            (429, 429, "upstream_rate_limit"),
            (502, 502, "upstream_error"),
        ]:
            mock_resp = Mock()
            mock_resp.status_code = status_code
            mock_get.return_value = mock_resp

            response = self.client.post("/api/routes/", self.valid_payload, format="json")
            self.assertEqual(response.status_code, expected_status)
            self.assertEqual(response.json()["error"], expected_err)
            self.assertNotIn("mock-secret-key-xyz", response.content.decode())
