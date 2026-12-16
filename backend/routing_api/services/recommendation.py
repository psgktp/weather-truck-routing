"""Route-level risk aggregation and deterministic route recommendation."""

from __future__ import annotations

from typing import Any

from routing_api.services.risk import RISK_SCORES, SCORE_TO_LEVEL, evaluate_checkpoint_risk

DECISION_SUPPORT_DISCLAIMER = (
    "Recommendation is decision support based on the supplied assessment rules "
    "and forecast data, not a guarantee of real-world driving safety."
)


def _segment_risk(cp_a_risk: dict[str, Any], cp_b_risk: dict[str, Any]) -> tuple[str, int | None]:
    """Assign segment risk conservatively using the higher risk of adjacent checkpoints.

    If either checkpoint is No Travel, the segment is No Travel.
    Otherwise, if either checkpoint has Unknown weather, the segment is marked Unknown
    so incomplete weather coverage is never masked as Low/safe.
    """
    lvl_a = cp_a_risk["risk_level"]
    lvl_b = cp_b_risk["risk_level"]

    if lvl_a == "No Travel" or lvl_b == "No Travel":
        return "No Travel", RISK_SCORES["No Travel"]
    if lvl_a == "Unknown" or lvl_b == "Unknown":
        return "Unknown", None

    score = max(int(cp_a_risk["risk_score"]), int(cp_b_risk["risk_score"]))
    return SCORE_TO_LEVEL[score], score


def evaluate_and_aggregate_route(
    route: dict[str, Any],
    checkpoints: list[dict[str, Any]],
    raw_segments: list[dict[str, Any]],
    load_weight_lbs: float,
) -> dict[str, Any]:
    """Attach risk evaluations to checkpoints and segments and compute route summary."""
    evaluated_checkpoints: list[dict[str, Any]] = []
    for cp in checkpoints:
        risk = evaluate_checkpoint_risk(cp.get("weather") or {}, load_weight_lbs)
        cp_clean = {k: v for k, v in cp.items() if k != "_eta_utc"}
        cp_clean["risk"] = risk
        evaluated_checkpoints.append(cp_clean)

    cp_by_id = {cp["checkpoint_id"]: cp for cp in evaluated_checkpoints}

    miles_by_level = {
        "Low": 0.0,
        "Moderate": 0.0,
        "High": 0.0,
        "Severe": 0.0,
        "No Travel": 0.0,
        "Unknown": 0.0,
    }
    weighted_score_sum = 0.0
    known_miles = 0.0
    segments: list[dict[str, Any]] = []

    for seg in raw_segments:
        cp_start = cp_by_id[seg["start_checkpoint_id"]]
        cp_end = cp_by_id[seg["end_checkpoint_id"]]
        seg_level, seg_score = _segment_risk(cp_start["risk"], cp_end["risk"])
        dist = float(seg.get("_distance_miles", seg["distance_miles"]))

        miles_by_level[seg_level] += dist
        if seg_score is not None and dist > 0:
            weighted_score_sum += seg_score * dist
            known_miles += dist

        segments.append(
            {
                "segment_index": seg["segment_index"],
                "start_checkpoint_id": seg["start_checkpoint_id"],
                "end_checkpoint_id": seg["end_checkpoint_id"],
                "distance_miles": dist,
                "risk_level": seg_level,
                "risk_score": seg_score,
                "geometry": seg["geometry"],
            }
        )

    known_cp_count = sum(1 for cp in evaluated_checkpoints if (cp.get("weather") or {}).get("available"))
    total_cp_count = len(evaluated_checkpoints)
    weather_coverage_complete = (
        known_cp_count == total_cp_count and miles_by_level["Unknown"] == 0.0
    )
    coverage_pct = round((known_cp_count / total_cp_count) * 100.0, 1) if total_cp_count else 0.0

    known_cp_scores = [
        cp["risk"]["risk_score"]
        for cp in evaluated_checkpoints
        if cp["risk"]["risk_score"] is not None
    ]
    if known_cp_scores:
        max_score = max(known_cp_scores)
        max_level = SCORE_TO_LEVEL[max_score]
    else:
        max_score = None
        max_level = "Unknown"

    avg_risk = weighted_score_sum / known_miles if known_miles > 0 else None

    summary = {
        "route_id": route["route_id"],
        "is_primary": route["is_primary"],
        "total_distance_miles": sum(miles_by_level.values()),
        "total_duration_seconds": int(route["duration_seconds"]),
        "duration_formatted": route["duration_formatted"],
        "departure_time": route["departure_time"],
        "estimated_arrival_time": route["estimated_arrival_time"],
        "low_risk_miles": miles_by_level["Low"],
        "moderate_risk_miles": miles_by_level["Moderate"],
        "high_risk_miles": miles_by_level["High"],
        "severe_risk_miles": miles_by_level["Severe"],
        "no_travel_miles": miles_by_level["No Travel"],
        "unknown_risk_miles": miles_by_level["Unknown"],
        "distance_weighted_average_risk": avg_risk,
        "overall_max_risk_level": max_level,
        "overall_max_risk_score": max_score,
        "weather_coverage_complete": weather_coverage_complete,
        "weather_coverage_percent": coverage_pct,
    }

    return {
        "route_id": route["route_id"],
        "is_primary": route["is_primary"],
        "distance_miles": summary["total_distance_miles"],
        "duration_seconds": summary["total_duration_seconds"],
        "duration_formatted": summary["duration_formatted"],
        "departure_time": summary["departure_time"],
        "estimated_arrival_time": summary["estimated_arrival_time"],
        "geometry": route["geometry"],
        "checkpoints": evaluated_checkpoints,
        "segments": segments,
        "summary": summary,
    }


def rank_and_recommend_routes(evaluated_routes: list[dict[str, Any]]) -> dict[str, Any]:
    """Deterministically rank routes and select the recommended route.

    Eligibility:
    - No 'No Travel' conditions (no_travel_miles == 0 and no 'No Travel' checkpoints).
    - Complete weather coverage (weather_coverage_complete is True).

    Lexicographic priority order:
    1. Fewest Severe miles
    2. Fewest High miles
    3. Lowest distance-weighted average risk
    4. Shortest travel time (seconds)
    """
    eligible: list[dict[str, Any]] = []
    ineligible: list[dict[str, Any]] = []

    for r in evaluated_routes:
        s = r["summary"]
        has_no_travel = s["no_travel_miles"] > 0 or any(
            cp["risk"]["risk_level"] == "No Travel" for cp in r["checkpoints"]
        )
        incomplete_weather = not s["weather_coverage_complete"]

        reasons: list[str] = []
        if has_no_travel:
            reasons.append("Contains No Travel weather/load conditions.")
        if incomplete_weather:
            reasons.append("Incomplete weather forecast coverage.")

        if reasons:
            ineligible.append({"route": r, "reasons": reasons})
        else:
            eligible.append(r)

    def sort_key(r: dict[str, Any]) -> tuple[float, float, float, int]:
        s = r["summary"]
        avg = (
            float(s["distance_weighted_average_risk"])
            if s["distance_weighted_average_risk"] is not None
            else float("inf")
        )
        return (
            float(s["severe_risk_miles"]),
            float(s["high_risk_miles"]),
            avg,
            int(s["total_duration_seconds"]),
        )

    eligible_sorted = sorted(eligible, key=sort_key)
    ineligible_sorted = sorted(ineligible, key=lambda item: sort_key(item["route"]))

    rankings: list[dict[str, Any]] = []
    rank_num = 1
    for r in eligible_sorted:
        s = r["summary"]
        rankings.append(
            {
                "rank": rank_num,
                "route_id": r["route_id"],
                "eligible": True,
                "exclusion_reasons": [],
                "severe_risk_miles": s["severe_risk_miles"],
                "high_risk_miles": s["high_risk_miles"],
                "distance_weighted_average_risk": s["distance_weighted_average_risk"],
                "total_duration_seconds": s["total_duration_seconds"],
                "duration_formatted": s["duration_formatted"],
            }
        )
        rank_num += 1

    for item in ineligible_sorted:
        r = item["route"]
        s = r["summary"]
        rankings.append(
            {
                "rank": None,
                "route_id": r["route_id"],
                "eligible": False,
                "exclusion_reasons": item["reasons"],
                "severe_risk_miles": s["severe_risk_miles"],
                "high_risk_miles": s["high_risk_miles"],
                "distance_weighted_average_risk": s["distance_weighted_average_risk"],
                "total_duration_seconds": s["total_duration_seconds"],
                "duration_formatted": s["duration_formatted"],
            }
        )

    if eligible_sorted:
        best = eligible_sorted[0]
        bs = best["summary"]
        recommended_id: str | None = best["route_id"]
        explanation = (
            f"Selected {recommended_id} using lexicographic priority "
            f"(Severe: {bs['severe_risk_miles']:.2f} mi, High: {bs['high_risk_miles']:.2f} mi, "
            f"Avg Risk: {format(bs['distance_weighted_average_risk'], '.4f') if bs['distance_weighted_average_risk'] is not None else 'Unknown'}, "
            f"Duration: {bs['duration_formatted']}). {DECISION_SUPPORT_DISCLAIMER}"
        )
    else:
        recommended_id = None
        all_reasons = sorted({reason for item in ineligible for reason in item["reasons"]})
        explanation = (
            "No route is eligible for recommendation: "
            + " ".join(all_reasons)
            + f" {DECISION_SUPPORT_DISCLAIMER}"
        )

    return {
        "recommended_route_id": recommended_id,
        "rankings": rankings,
        "decision_criteria": [
            "1. Fewest Severe-risk miles",
            "2. Fewest High-risk miles",
            "3. Lowest distance-weighted average risk",
            "4. Shortest travel time",
        ],
        "recommendation_explanation": explanation,
    }
