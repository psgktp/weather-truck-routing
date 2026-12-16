import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { RecommendationPanel } from "../components/RecommendationPanel";
import { RouteComparisonList } from "../components/RouteComparisonList";

const MOCK_PLAN = {
  requested_route_count: 3,
  returned_route_count: 2,
  message: "TomTom returned 2 genuine route(s) instead of 3.",
  recommended_route_id: "route-2",
  recommendation_explanation:
    "Selected route-2 using lexicographic priority (Severe: 0.0 mi, High: 0.0 mi, Avg Risk: 0.20, Duration: 3h 20m).",
  decision_criteria: [
    "1. Fewest Severe-risk miles",
    "2. Fewest High-risk miles",
    "3. Lowest distance-weighted average risk",
    "4. Shortest travel time",
  ],
  weather_coverage_warnings: [],
  routes: [
    {
      route_id: "route-1",
      is_primary: true,
      summary: {
        route_id: "route-1",
        is_primary: true,
        total_distance_miles: 185.0,
        total_duration_seconds: 10800,
        duration_formatted: "3h 0m",
        departure_time: "2026-12-17T14:00:00+00:00",
        estimated_arrival_time: "2026-12-17T17:00:00+00:00",
        low_risk_miles: 135.0,
        moderate_risk_miles: 0.0,
        high_risk_miles: 50.0,
        severe_risk_miles: 0.0,
        no_travel_miles: 0.0,
        unknown_risk_miles: 0.0,
        distance_weighted_average_risk: 0.54,
        overall_max_risk_level: "High",
        weather_coverage_complete: true,
        weather_coverage_percent: 100.0,
      },
    },
    {
      route_id: "route-2",
      is_primary: false,
      summary: {
        route_id: "route-2",
        is_primary: false,
        total_distance_miles: 195.0,
        total_duration_seconds: 12000,
        duration_formatted: "3h 20m",
        departure_time: "2026-12-17T14:00:00+00:00",
        estimated_arrival_time: "2026-12-17T17:20:00+00:00",
        low_risk_miles: 155.0,
        moderate_risk_miles: 40.0,
        high_risk_miles: 0.0,
        severe_risk_miles: 0.0,
        no_travel_miles: 0.0,
        unknown_risk_miles: 0.0,
        distance_weighted_average_risk: 0.2,
        overall_max_risk_level: "Moderate",
        weather_coverage_complete: true,
        weather_coverage_percent: 100.0,
      },
    },
  ],
  rankings: [
    { rank: 1, route_id: "route-2", eligible: true },
    { rank: 2, route_id: "route-1", eligible: true },
  ],
};

describe("RouteComparisonList and RecommendationPanel", () => {
  it("renders only returned routes without fabricating a third route and supports selection", async () => {
    const onSelectRoute = vi.fn();
    const user = userEvent.setup();

    render(
      <RouteComparisonList
        planResult={MOCK_PLAN}
        selectedRouteId="route-2"
        activeTimezone="America/Chicago"
        onSelectRoute={onSelectRoute}
      />
    );

    expect(screen.getByText(/Route Comparison \(2 routes\)/i)).toBeInTheDocument();
    expect(screen.queryByText("route-3")).not.toBeInTheDocument();

    const route1Btn = screen.getByRole("button", { name: /route-1/i });
    await user.click(route1Btn);
    expect(onSelectRoute).toHaveBeenCalledWith("route-1");
  });

  it("displays backend recommendation, priority criteria, and decision-support notice", () => {
    render(<RecommendationPanel planResult={MOCK_PLAN} />);

    expect(
      screen.getByText(/Recommended Route: route-2/i)
    ).toBeInTheDocument();
    expect(screen.getByText(/1\. Fewest Severe-risk miles/i)).toBeInTheDocument();
    expect(
      screen.getByText(/not a guarantee of real-world road safety/i)
    ).toBeInTheDocument();
  });
});
