"""Automated tests for weather and load-dependent risk engine."""

from math import inf, nextafter

from django.test import SimpleTestCase

from routing_api.services.risk import evaluate_checkpoint_risk


def _weather(wind: float, rain: float, snow: float) -> dict:
    return {
        "available": True,
        "wind_speed_mph": wind,
        "rain_in_hr": rain,
        "snowfall_in_hr": snow,
        "missing_fields": [],
    }


class RiskEngineTests(SimpleTestCase):
    def test_wind_thresholds_and_overlapping_boundaries(self):
        cases = [
            (24.9, "Low", 0),
            (25.0, "Moderate", 1),
            (34.9, "Moderate", 1),
            (35.0, "High", 2),
            (44.9, "High", 2),
            (45.0, "Severe", 3),
            (54.9, "Severe", 3),
            (55.0, "No Travel", 4),
        ]
        for wind, expected_lvl, expected_score in cases:
            res = evaluate_checkpoint_risk(_weather(wind, 0.0, 0.0), load_weight_lbs=0.0)
            self.assertEqual(res["risk_level"], expected_lvl, f"wind={wind}")
            self.assertEqual(res["risk_score"], expected_score, f"wind={wind}")

    def test_rain_thresholds_inclusive_severe_and_no_travel(self):
        cases = [
            (0.09, "Low", 0),
            (0.10, "Moderate", 1),
            (0.24, "Moderate", 1),
            (0.25, "High", 2),
            (0.49, "High", 2),
            (0.50, "Severe", 3),
            (1.00, "Severe", 3),
            (nextafter(1.0, inf), "No Travel", 4),
        ]
        for rain, expected_lvl, expected_score in cases:
            res = evaluate_checkpoint_risk(_weather(5.0, rain, 0.0), load_weight_lbs=10000.0)
            self.assertEqual(res["risk_level"], expected_lvl, f"rain={rain}")
            self.assertEqual(res["risk_score"], expected_score, f"rain={rain}")

    def test_snow_thresholds_inclusive_severe_and_no_travel(self):
        cases = [
            (0.49, "Low", 0),
            (0.50, "Moderate", 1),
            (0.99, "Moderate", 1),
            (1.00, "High", 2),
            (1.99, "High", 2),
            (2.00, "Severe", 3),
            (3.00, "Severe", 3),
            (nextafter(3.0, inf), "No Travel", 4),
        ]
        for snow, expected_lvl, expected_score in cases:
            res = evaluate_checkpoint_risk(_weather(5.0, 0.0, snow), load_weight_lbs=10000.0)
            self.assertEqual(res["risk_level"], expected_lvl, f"snow={snow}")
            self.assertEqual(res["risk_score"], expected_score, f"snow={snow}")

    def test_load_thresholds_strict_greater_than(self):
        # Exactly 30,000 lb at 45 mph -> Severe (NOT No Travel)
        res_30k = evaluate_checkpoint_risk(_weather(45.0, 0.0, 0.0), load_weight_lbs=30000.0)
        self.assertEqual(res_30k["risk_level"], "Severe")

        # Immediately above 30,000 lb at 45 mph -> No Travel
        res_above_30k = evaluate_checkpoint_risk(_weather(45.0, 0.0, 0.0), load_weight_lbs=nextafter(30000.0, inf))
        self.assertEqual(res_above_30k["risk_level"], "No Travel")

        # Exactly 40,000 lb at 35 mph -> High (NOT Severe)
        res_40k = evaluate_checkpoint_risk(_weather(35.0, 0.0, 0.0), load_weight_lbs=40000.0)
        self.assertEqual(res_40k["risk_level"], "High")

        # Immediately above 40,000 lb at 35 mph -> Severe
        res_above_40k = evaluate_checkpoint_risk(_weather(35.0, 0.0, 0.0), load_weight_lbs=nextafter(40000.0, inf))
        self.assertEqual(res_above_40k["risk_level"], "Severe")

        # >= 55 mph is No Travel even at 0 lb (empty truck)
        res_empty_55 = evaluate_checkpoint_risk(_weather(55.0, 0.0, 0.0), load_weight_lbs=0.0)
        self.assertEqual(res_empty_55["risk_level"], "No Travel")

    def test_multiple_simultaneous_conditions_and_missing_weather(self):
        # Moderate wind (28 mph), High rain (0.30 in/hr), Severe snow (2.5 in/hr) -> Severe
        res = evaluate_checkpoint_risk(_weather(28.0, 0.30, 2.5), load_weight_lbs=20000.0)
        self.assertEqual(res["risk_level"], "Severe")
        self.assertEqual(res["component_risks"]["wind"], "Moderate")
        self.assertEqual(res["component_risks"]["rain"], "High")
        self.assertEqual(res["component_risks"]["snow"], "Severe")
        self.assertTrue(any("Snowfall" in r for r in res["reasons"]))

        # Missing weather -> Unknown, never Low
        unknown = evaluate_checkpoint_risk({"available": False, "missing_fields": ["wind_speed_mph"]}, 20000.0)
        self.assertEqual(unknown["risk_level"], "Unknown")
        self.assertIsNone(unknown["risk_score"])
