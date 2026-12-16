import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { RecommendationPanel } from "../components/RecommendationPanel";
import { StatusBanner } from "../components/StatusBanner";

describe("Loading, Error, and No Travel States", () => {
  it("renders loading progress indicator", () => {
    render(
      <StatusBanner
        isLoading={true}
        error={null}
        onRetry={vi.fn()}
        hasLastPayload={false}
        planResult={null}
      />
    );
    expect(
      screen.getByText(/Calculating truck routes, generating checkpoints/i)
    ).toBeInTheDocument();
  });

  it("renders error banner with working Retry button", async () => {
    const onRetry = vi.fn();
    const user = userEvent.setup();
    render(
      <StatusBanner
        isLoading={false}
        error={{ message: "Routing service timed out." }}
        onRetry={onRetry}
        hasLastPayload={true}
        planResult={null}
      />
    );

    expect(screen.getByRole("alert")).toHaveTextContent("Routing service timed out.");
    await user.click(screen.getByRole("button", { name: /Retry/i }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it("renders No Travel warning, incomplete weather warning, and ineligible recommendation", () => {
    const unsafePlan = {
      requested_route_count: 3,
      returned_route_count: 1,
      message: "TomTom returned 1 genuine route(s) instead of 3.",
      recommended_route_id: null,
      recommendation_explanation:
        "No route is eligible for recommendation: Contains No Travel weather/load conditions.",
      decision_criteria: [],
      weather_coverage_warnings: ["Route route-1 has incomplete weather coverage (80%)."],
      routes: [
        {
          route_id: "route-1",
          summary: { no_travel_miles: 25.0 },
        },
      ],
    };

    render(
      <>
        <StatusBanner
          isLoading={false}
          error={null}
          onRetry={vi.fn()}
          hasLastPayload={true}
          planResult={unsafePlan}
        />
        <RecommendationPanel planResult={unsafePlan} />
      </>
    );

    expect(screen.getByText(/No Travel alert:/i)).toBeInTheDocument();
    expect(
      screen.getByText(/Incomplete Weather Coverage Warning/i)
    ).toBeInTheDocument();
    expect(
      screen.getByText(/No Route Eligible for Recommendation/i)
    ).toBeInTheDocument();
  });
});
