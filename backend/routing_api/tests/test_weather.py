"""Automated tests for Open-Meteo weather integration and unit normalization."""

from datetime import datetime, timezone
from unittest.mock import Mock, patch

import requests
from django.test import SimpleTestCase

from routing_api.exceptions import ExternalServiceError, UpstreamTimeoutError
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
