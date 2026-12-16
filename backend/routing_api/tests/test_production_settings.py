import os
import runpy
import secrets
from pathlib import Path
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.test import Client, SimpleTestCase

SETTINGS_FILE = Path(__file__).resolve().parents[2] / "config" / "settings.py"


class ProductionSettingsTests(SimpleTestCase):
    def load_settings(self, env=None, *, production=True):
        environment = {"DJANGO_DEBUG": "True"}
        if production:
            environment.update(
                RENDER="true",
                DJANGO_SECRET_KEY=secrets.token_urlsafe(48),
                DJANGO_ALLOWED_HOSTS="demo-backend.example",
                CORS_ALLOWED_ORIGINS="https://demo-front.example",
                UPSTASH_REDIS_REST_URL="https://quota.example.invalid",
                UPSTASH_REDIS_REST_TOKEN="placeholder-for-test",
            )
        environment.update(env or {})
        with patch.dict(os.environ, environment, clear=True), patch("dotenv.load_dotenv"):
            return runpy.run_path(str(SETTINGS_FILE))

    def test_render_forces_production_security_and_requires_shared_store(self):
        config = self.load_settings()
        self.assertTrue(config["DJANGO_PRODUCTION"])
        self.assertFalse(config["DEBUG"])
        self.assertTrue(config["SECURE_SSL_REDIRECT"])
        self.assertGreater(config["SECURE_HSTS_SECONDS"], 0)
        self.assertEqual(config["ALLOWED_HOSTS"], ["demo-backend.example"])
        self.assertEqual(config["CORS_ALLOWED_ORIGINS"], ["https://demo-front.example"])
        for invalid in (
            {"UPSTASH_REDIS_REST_TOKEN": ""},
            {"UPSTASH_REDIS_REST_URL": "http://quota.example.invalid"},
            {"DJANGO_SECRET_KEY": "replace-with-a-secure-random-secret-key"},
            {"DJANGO_ALLOWED_HOSTS": "*"},
            {"CORS_ALLOWED_ORIGINS": "http://demo-front.example"},
            {"UPSTREAM_QUOTA_OPEN_METEO": "160,700,0"},
        ):
            with self.subTest(setting=next(iter(invalid))), self.assertRaises(ImproperlyConfigured):
                self.load_settings(invalid)

    def test_render_proxy_cors_and_internal_health_check(self):
        config = self.load_settings()
        names = (
            "ALLOWED_HOSTS", "CORS_ALLOWED_ORIGINS", "SECURE_PROXY_SSL_HEADER",
            "SECURE_SSL_REDIRECT", "SECURE_HSTS_SECONDS", "SECURE_REDIRECT_EXEMPT",
        )
        with self.settings(**{name: config[name] for name in names}):
            client = Client(HTTP_HOST="demo-backend.example")
            proxy = {"HTTP_X_FORWARDED_PROTO": "https"}
            health = client.get("/api/health/", **proxy, HTTP_ORIGIN="https://demo-front.example")
            self.assertEqual(health.status_code, 200)
            self.assertEqual(health["Access-Control-Allow-Origin"], "https://demo-front.example")
            self.assertIn("max-age=", health["Strict-Transport-Security"])
            denied = client.get("/api/health/", **proxy, HTTP_ORIGIN="https://other.example")
            self.assertNotIn("Access-Control-Allow-Origin", denied)
            self.assertEqual(client.get("/api/health/").status_code, 200)
            self.assertEqual(client.get("/api/geocode/").status_code, 301)
            self.assertEqual(client.get("/api/geocode/", **proxy).status_code, 400)
            preflight = client.options(
                "/api/plan/", **proxy, HTTP_ORIGIN="https://demo-front.example",
                HTTP_ACCESS_CONTROL_REQUEST_METHOD="POST",
                HTTP_ACCESS_CONTROL_REQUEST_HEADERS="content-type",
            )
            self.assertEqual(preflight["Access-Control-Allow-Origin"], "https://demo-front.example")

    def test_local_debug_keeps_http_and_does_not_require_redis(self):
        config = self.load_settings(production=False)
        self.assertTrue(config["DEBUG"])
        self.assertFalse(config["DJANGO_PRODUCTION"])
        self.assertNotIn("SECURE_SSL_REDIRECT", config)
        self.assertEqual(config["UPSTASH_REDIS_REST_URL"], "")
