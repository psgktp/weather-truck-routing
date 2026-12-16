"""Automated tests for GET /api/health/."""

from django.test import SimpleTestCase, override_settings
from rest_framework.test import APIClient


class HealthEndpointTests(SimpleTestCase):
    def setUp(self):
        self.client = APIClient()

    @override_settings(TOMTOM_API_KEY="test-key-123")
    def test_health_returns_ok_and_configured_true(self):
        response = self.client.get("/api/health/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "status": "ok",
                "service": "weather-truck-routing-backend",
                "tomtom_configured": True,
            },
        )

    @override_settings(TOMTOM_API_KEY="")
    def test_health_reports_unconfigured_when_key_missing(self):
        response = self.client.get("/api/health/")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["tomtom_configured"])
