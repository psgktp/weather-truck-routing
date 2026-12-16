import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi, beforeEach } from "vitest";
import { TripPlannerForm } from "../components/TripPlannerForm";
import * as api from "../services/api";
import { buildIsoWithTimezone } from "../utils/validation";

vi.mock("../services/api", async () => {
  const actual = await vi.importActual("../services/api");
  return {
    ...actual,
    geocodeLocations: vi.fn(),
  };
});

describe("TripPlannerForm and Geocoding", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("validates missing origin/destination and rejects invalid load weight", async () => {
    const onSubmit = vi.fn();
    const user = userEvent.setup();
    render(<TripPlannerForm onSubmit={onSubmit} isLoading={false} />);

    const weightInput = screen.getByLabelText(/Cargo Load Weight/i);
    await user.clear(weightInput);
    await user.type(weightInput, "-100");

    await user.click(screen.getByRole("button", { name: /Analyze Routes/i }));

    expect(
      await screen.findByText(/Select a valid origin location/i)
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Select a valid destination location/i)
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Cargo weight must be between 0 and 150,000 lbs/i)
    ).toBeInTheDocument();
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("defaults checkpoint interval to 25 mi and supports geocoding autocomplete & submission", async () => {
    api.geocodeLocations.mockImplementation(async (q) => {
      if (q.toLowerCase().includes("chicago")) {
        return {
          query: q,
          count: 1,
          results: [
            {
              formatted_address: "Chicago, IL",
              latitude: 41.8832,
              longitude: -87.6324,
              country: "United States",
              region: "Illinois",
            },
          ],
        };
      }
      if (q.toLowerCase().includes("indy") || q.toLowerCase().includes("indianapolis")) {
        return {
          query: q,
          count: 1,
          results: [
            {
              formatted_address: "Indianapolis, IN",
              latitude: 39.7684,
              longitude: -86.1581,
              country: "United States",
              region: "Indiana",
            },
          ],
        };
      }
      return { query: q, count: 0, results: [] };
    });

    const onSubmit = vi.fn();
    const user = userEvent.setup();
    render(<TripPlannerForm onSubmit={onSubmit} isLoading={false} />);

    // Default interval 25 mi is pressed
    expect(screen.getByRole("button", { name: "25 mi" })).toHaveAttribute(
      "aria-pressed",
      "true"
    );

    const originInput = screen.getByLabelText("Origin");
    await user.type(originInput, "Chicago");
    const originOption = await screen.findByRole("option", { name: /Chicago, IL/i });
    await user.click(originOption);

    const destInput = screen.getByLabelText("Destination");
    await user.type(destInput, "Indianapolis");
    const destOption = await screen.findByRole("option", { name: /Indianapolis, IN/i });
    await user.click(destOption);

    await user.click(screen.getByRole("button", { name: "10 mi" }));
    await user.click(screen.getByRole("button", { name: /Analyze Routes/i }));

    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    const [payload] = onSubmit.mock.calls[0];
    expect(payload.origin.name).toBe("Chicago, IL");
    expect(payload.destination.name).toBe("Indianapolis, IN");
    expect(payload.checkpoint_interval_miles).toBe(10);
    expect(payload.departure_time).toMatch(/[+-]\d{2}:\d{2}$/);
  });

  it("shows no-results message when geocoding returns empty results", async () => {
    api.geocodeLocations.mockResolvedValue({ query: "Zzz", count: 0, results: [] });
    const user = userEvent.setup();
    render(<TripPlannerForm onSubmit={vi.fn()} isLoading={false} />);

    const originInput = screen.getByLabelText("Origin");
    await user.type(originInput, "Zzzzzz");

    expect(
      await screen.findByText(/No matching locations found/i)
    ).toBeInTheDocument();
  });

  it("converts wall-clock date/time + IANA timezone to explicit ISO-8601 offset", () => {
    const iso = buildIsoWithTimezone("2026-12-17", "08:30", "America/Chicago");
    expect(iso).toBe("2026-12-17T08:30:00-06:00");
  });
});
