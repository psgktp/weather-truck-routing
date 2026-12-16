"""Automated tests for GET /api/geocode/."""

from unittest.mock import Mock, patch

import requests
from django.test import SimpleTestCase, override_settings
from rest_framework.test import APIClient


@override_settings(TOMTOM_API_KEY="mock-secret-key-xyz")
class GeocodeEndpointTests(SimpleTestCase):
    def setUp(self):
        self.client = APIClient()

    def test_geocode_missing_or_blank_query_returns_400(self):
        for url in ("/api/geocode/", "/api/geocode/?q=", "/api/geocode/?q=%20%20", "/api/geocode/?q=a"):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.json()["error"], "validation_error")

    @patch("routing_api.services.geocoding.requests.get")
    def test_geocode_success_normalizes_results(self, mock_get):
        mock_resp = Mock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "results": [
                {
                    "address": {
                        "freeformAddress": "Chicago, IL",
                        "country": "United States",
                        "countrySubdivisionName": "Illinois",
                    },
                    "position": {"lat": 41.8832, "lon": -87.6324},
                }
            ]
        }
        mock_get.return_value = mock_resp

        response = self.client.get("/api/geocode/?q=Chicago,%20IL")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["count"], 1)
        self.assertEqual(
            data["results"][0],
            {
                "formatted_address": "Chicago, IL",
                "latitude": 41.8832,
                "longitude": -87.6324,
                "country": "United States",
                "region": "Illinois",
            },
        )
        # Verify SSL verification and timeout were passed
        _, kwargs = mock_get.call_args
        self.assertTrue(kwargs["verify"])
        self.assertGreater(kwargs["timeout"], 0)

    @patch("routing_api.services.geocoding.requests.get")
    def test_geocode_unknown_location_returns_empty_list(self, mock_get):
        mock_resp = Mock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"results": []}
        mock_get.return_value = mock_resp

        response = self.client.get("/api/geocode/?q=NonexistentCityXYZ")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["count"], 0)
        self.assertEqual(response.json()["results"], [])

    @override_settings(TOMTOM_API_KEY="")
    def test_geocode_missing_credentials_returns_503(self):
        response = self.client.get("/api/geocode/?q=Chicago")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"], "missing_api_credentials")

    @patch("routing_api.services.geocoding.requests.get")
    def test_geocode_timeout_returns_504(self, mock_get):
        mock_get.side_effect = requests.Timeout("timed out")
        response = self.client.get("/api/geocode/?q=Chicago")
        self.assertEqual(response.status_code, 504)
        self.assertEqual(response.json()["error"], "upstream_timeout")
        self.assertNotIn("mock-secret-key-xyz", response.content.decode())

    @patch("routing_api.services.geocoding.requests.get")
    def test_geocode_upstream_failures_do_not_leak_key(self, mock_get):
        for status_code, expected_status, expected_err in [
            (401, 502, "upstream_auth_error"),
            (403, 502, "upstream_auth_error"),
            (429, 429, "upstream_rate_limit"),
            (500, 502, "upstream_error"),
        ]:
            mock_resp = Mock()
            mock_resp.status_code = status_code
            mock_get.return_value = mock_resp

            response = self.client.get("/api/geocode/?q=Chicago")
            self.assertEqual(response.status_code, expected_status)
            self.assertEqual(response.json()["error"], expected_err)
            self.assertNotIn("mock-secret-key-xyz", response.content.decode())
