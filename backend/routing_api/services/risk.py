"""Weather and load-dependent risk calculation engine."""

from __future__ import annotations

from typing import Any

RISK_SCORES: dict[str, int] = {
    "Low": 0,
    "Moderate": 1,
    "High": 2,
    "Severe": 3,
    "No Travel": 4,
}
SCORE_TO_LEVEL: dict[int, str] = {v: k for k, v in RISK_SCORES.items()}


def _classify_wind(wind_mph: float) -> str:
    """Classify wind speed (mph). Overlapping boundaries resolve to higher risk."""
    if wind_mph >= 55.0:
        return "No Travel"
    if wind_mph >= 45.0:
        return "Severe"
    if wind_mph >= 35.0:
        return "High"
    if wind_mph >= 25.0:
        return "Moderate"
    return "Low"


def _classify_rain(rain_in_hr: float) -> str:
    """Classify rain rate (in/hr). Severe is [0.50, 1.00] inclusive; > 1.00 is No Travel."""
    if rain_in_hr > 1.00:
        return "No Travel"
    if rain_in_hr >= 0.50:
        return "Severe"
    if rain_in_hr >= 0.25:
        return "High"
    if rain_in_hr >= 0.10:
        return "Moderate"
    return "Low"


def _classify_snow(snow_in_hr: float) -> str:
    """Classify snowfall rate (in/hr). Severe is [2.0, 3.0] inclusive; > 3.0 is No Travel."""
    if snow_in_hr > 3.0:
        return "No Travel"
    if snow_in_hr >= 2.0:
        return "Severe"
    if snow_in_hr >= 1.0:
        return "High"
    if snow_in_hr >= 0.5:
        return "Moderate"
    return "Low"


def _classify_load_adjusted_wind(wind_mph: float, load_weight_lbs: float) -> tuple[str, str | None]:
    """Apply strict greater-than cargo load thresholds to wind risk."""
    if wind_mph >= 55.0:
        return "No Travel", f"Wind {wind_mph:.1f} mph (>= 55 mph) triggers No Travel regardless of load."
    if 45.0 <= wind_mph < 55.0 and load_weight_lbs > 30000.0:
        return (
            "No Travel",
            f"Wind {wind_mph:.1f} mph (45 to <55 mph) with cargo {load_weight_lbs:,.0f} lb (> 30,000 lb) triggers No Travel.",
        )
    if 35.0 <= wind_mph < 45.0 and load_weight_lbs > 40000.0:
        return (
            "Severe",
            f"Wind {wind_mph:.1f} mph (35 to <45 mph) with cargo {load_weight_lbs:,.0f} lb (> 40,000 lb) escalates risk to Severe.",
        )
    return _classify_wind(wind_mph), None


def evaluate_checkpoint_risk(
    weather: dict[str, Any], load_weight_lbs: float
) -> dict[str, Any]:
    """Evaluate checkpoint risk from normalized weather and cargo load weight."""
    if not weather or not weather.get("available"):
        # Missing observations cannot cancel a No Travel threshold already observed.
        observed = {
            "wind_speed_mph": 0.0,
            "rain_in_hr": 0.0,
            "snowfall_in_hr": 0.0,
            **{key: value for key, value in (weather or {}).items() if value is not None},
            "available": True,
        }
        known_risk = evaluate_checkpoint_risk(observed, load_weight_lbs)
        if known_risk["risk_level"] == "No Travel":
            for field, components in (
                ("wind_speed_mph", ("wind", "load_adjusted_wind")),
                ("rain_in_hr", ("rain",)),
                ("snowfall_in_hr", ("snow",)),
            ):
                if (weather or {}).get(field) is None:
                    for component in components:
                        known_risk["component_risks"][component] = "Unknown"
            return known_risk
        missing = (weather or {}).get("missing_fields") or ["weather_data"]
        return {
            "risk_level": "Unknown",
            "risk_score": None,
            "component_risks": {
                "wind": "Unknown",
                "rain": "Unknown",
                "snow": "Unknown",
                "load_adjusted_wind": "Unknown",
            },
            "reasons": [
                f"Weather forecast unavailable for checkpoint (missing: {', '.join(missing)})."
            ],
        }

    wind_mph = float(weather["wind_speed_mph"])
    rain_in_hr = float(weather["rain_in_hr"])
    snow_in_hr = float(weather["snowfall_in_hr"])

    wind_level = _classify_wind(wind_mph)
    rain_level = _classify_rain(rain_in_hr)
    snow_level = _classify_snow(snow_in_hr)
    load_wind_level, load_reason = _classify_load_adjusted_wind(wind_mph, load_weight_lbs)

    component_scores = [
        RISK_SCORES[wind_level],
        RISK_SCORES[rain_level],
        RISK_SCORES[snow_level],
        RISK_SCORES[load_wind_level],
    ]
    final_score = max(component_scores)
    final_level = SCORE_TO_LEVEL[final_score]

    reasons: list[str] = []
    if final_score == 0:
        reasons.append(
            f"All conditions within Low risk thresholds (wind {wind_mph:.1f} mph, rain {rain_in_hr:.2f} in/hr, snow {snow_in_hr:.2f} in/hr)."
        )
    else:
        if RISK_SCORES[wind_level] == final_score:
            reasons.append(f"Wind speed {wind_mph:.1f} mph ({wind_level}).")
        if RISK_SCORES[rain_level] == final_score:
            reasons.append(f"Rain rate {rain_in_hr:.2f} in/hr ({rain_level}).")
        if RISK_SCORES[snow_level] == final_score:
            reasons.append(f"Snowfall rate {snow_in_hr:.2f} in/hr ({snow_level}).")
        if load_reason and RISK_SCORES[load_wind_level] == final_score:
            reasons.append(load_reason)

    return {
        "risk_level": final_level,
        "risk_score": final_score,
        "component_risks": {
            "wind": wind_level,
            "rain": rain_level,
            "snow": snow_level,
            "load_adjusted_wind": load_wind_level,
        },
        "reasons": reasons,
    }
