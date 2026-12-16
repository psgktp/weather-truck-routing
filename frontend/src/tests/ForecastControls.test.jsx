import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi, beforeEach } from "vitest";
import { ForecastControls } from "../components/ForecastControls";
import { useCorridorForecast } from "../hooks/useCorridorForecast";
import * as api from "../services/api";

vi.mock("../services/api", async () => {
  const actual = await vi.importActual("../services/api");
  return {
    ...actual,
    fetchCorridorForecast: vi.fn(),
  };
});

function buildMockForecast({ missingHour = null } = {}) {
  const base = new Date("2026-12-17T14:00:00Z");
  const timestamps = Array.from({ length: 49 }, (_, h) =>
    new Date(base.getTime() + h * 3600000).toISOString()
  );
  const wind = Array.from({ length: 49 }, (_, h) => 10 + h * 0.5);
  const rain = Array.from({ length: 49 }, (_, h) => (h === 12 ? 0.35 : 0.0));
  const snow = Array.from({ length: 49 }, (_, h) => (h === 24 ? 1.25 : 0.0));

  if (missingHour !== null) {
    wind[missingHour] = null;
    rain[missingHour] = null;
    snow[missingHour] = null;
  }

  return {
    reference_time: timestamps[0],
    timestamps,
    sampling: {
      strategy: "corridor_grid",
      cell_lat_deg: 0.25,
      cell_lon_deg: 0.32,
      approx_resolution_miles: 17.3,
      sample_count: 1,
    },
    units: { wind: "mph", rain: "in/hr", snow: "in/hr" },
    cells: [
      {
        cell_id: "cell-1",
        latitude: 41.8,
        longitude: -87.6,
        wind,
        rain,
        snow,
      },
    ],
    warnings:
      missingHour !== null
        ? ["Forecast coverage is incomplete for 1 of 49 hourly frames."]
        : [],
  };
}

const MOCK_PLAN = {
  request: { departure_time: "2026-12-17T14:00:00Z" },
  routes: [
    {
      route_id: "route-1",
      geometry: {
        type: "LineString",
        coordinates: [
          [-87.63, 41.88],
          [-86.15, 39.77],
        ],
      },
    },
  ],
};

function HookHarness({ planResult }) {
  const fc = useCorridorForecast(planResult);
  return (
    <ForecastControls
      planResult={planResult}
      forecastData={fc.forecastData}
      isLoadingForecast={fc.isLoadingForecast}
      forecastError={fc.forecastError}
      heatmapEnabled={fc.heatmapEnabled}
      onToggleHeatmap={fc.setHeatmapEnabled}
      weatherMode={fc.weatherMode}
      onChangeWeatherMode={fc.setWeatherMode}
      hourOffset={fc.hourOffset}
      onChangeHourOffset={fc.setHourOffset}
      activeTimezone="UTC"
      onRetry={fc.retryForecast}
    />
  );
}

describe("ForecastControls and useCorridorForecast", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("supports 0-48h slider, variable switching, and overlay toggle without repeated API calls", async () => {
    api.fetchCorridorForecast.mockResolvedValue(buildMockForecast());
    const user = userEvent.setup();

    render(<HookHarness planResult={MOCK_PLAN} />);

    // Wait for initial forecast fetch
    const slider = await screen.findByLabelText(/Forecast hour offset/i);
    expect(slider).toHaveAttribute("min", "0");
    expect(slider).toHaveAttribute("max", "48");
    expect(api.fetchCorridorForecast).toHaveBeenCalledTimes(1);

    // Move slider locally to hour 12 and hour 48
    fireEvent.change(slider, { target: { value: "12" } });
    expect(screen.getByText(/Forecast \+12h:/i)).toBeInTheDocument();

    fireEvent.change(slider, { target: { value: "48" } });
    expect(screen.getByText(/Forecast \+48h:/i)).toBeInTheDocument();

    // Switch weather variables locally
    await user.click(screen.getByRole("button", { name: "Rain" }));
    expect(screen.getByText("Rainfall Rate (in/hr)")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Snow" }));
    expect(screen.getByText("Snowfall Rate (in/hr)")).toBeInTheDocument();

    // Toggle overlay visibility
    const toggleBtn = screen.getByRole("button", { name: /Overlay On/i });
    await user.click(toggleBtn);
    expect(
      screen.getByRole("button", { name: /Overlay Off/i })
    ).toHaveAttribute("aria-pressed", "false");

    // Still only 1 API call total!
    expect(api.fetchCorridorForecast).toHaveBeenCalledTimes(1);
  });

  it("shows missing forecast warning without treating null as zero", () => {
    const forecastWithGap = buildMockForecast({ missingHour: 6 });

    render(
      <ForecastControls
        planResult={MOCK_PLAN}
        forecastData={forecastWithGap}
        isLoadingForecast={false}
        forecastError={null}
        heatmapEnabled={true}
        onToggleHeatmap={vi.fn()}
        weatherMode="rain"
        onChangeWeatherMode={vi.fn()}
        hourOffset={6}
        onChangeHourOffset={vi.fn()}
        activeTimezone="UTC"
        onRetry={vi.fn()}
      />
    );

    expect(
      screen.getByText(/1 of 1 corridor cells lack forecast coverage at Hour \+6/i)
    ).toBeInTheDocument();
    expect(
      screen.getByText(/No valid forecast data for Hour \+6/i)
    ).toBeInTheDocument();
  });

  it("renders loading and error retry states cleanly", async () => {
    const onRetry = vi.fn();
    const user = userEvent.setup();

    const { rerender } = render(
      <ForecastControls
        planResult={MOCK_PLAN}
        forecastData={null}
        isLoadingForecast={true}
        forecastError={null}
        heatmapEnabled={true}
        onToggleHeatmap={vi.fn()}
        weatherMode="wind"
        onChangeWeatherMode={vi.fn()}
        hourOffset={0}
        onChangeHourOffset={vi.fn()}
        activeTimezone="UTC"
        onRetry={onRetry}
      />
    );

    expect(
      screen.getByText(/Fetching 49 hourly Open-Meteo corridor forecast frames/i)
    ).toBeInTheDocument();

    rerender(
      <ForecastControls
        planResult={MOCK_PLAN}
        forecastData={null}
        isLoadingForecast={false}
        forecastError={{ message: "Weather service timed out." }}
        heatmapEnabled={true}
        onToggleHeatmap={vi.fn()}
        weatherMode="wind"
        onChangeWeatherMode={vi.fn()}
        hourOffset={0}
        onChangeHourOffset={vi.fn()}
        activeTimezone="UTC"
        onRetry={onRetry}
      />
    );

    expect(screen.getByRole("alert")).toHaveTextContent(
      "Weather heatmap unavailable: Weather service timed out."
    );
    await user.click(screen.getByRole("button", { name: /Retry/i }));
    await waitFor(() => expect(onRetry).toHaveBeenCalledTimes(1));
  });
});
