import { act, renderHook, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { useCorridorForecast } from "../hooks/useCorridorForecast";
import { fetchCorridorForecast } from "../services/api";
import { getWeatherCellStyle } from "../constants/weather";

vi.mock("../services/api", () => ({
  downsampleCoordinates: (coordinates) => coordinates,
  fetchCorridorForecast: vi.fn(),
}));

function plan(routeId) {
  return {
    request: { departure_time: "2026-12-17T10:00:00Z" },
    recommended_route_id: routeId,
    routes: [{ route_id: routeId, geometry: { coordinates: [[-87, 41], [-88, 42]] } }],
  };
}

it("ignores a superseded response and keeps timeline controls local", async () => {
  let resolveOld;
  let resolveNew;
  fetchCorridorForecast.mockReset()
    .mockImplementationOnce(() => new Promise((resolve) => { resolveOld = resolve; }))
    .mockImplementationOnce(() => new Promise((resolve) => { resolveNew = resolve; }));
  const first = plan("first");
  const second = plan("second");
  const { result, rerender } = renderHook(useCorridorForecast, { initialProps: first });
  rerender(second);
  await act(async () => resolveOld({ cells: ["old"] }));
  expect(result.current.isLoadingForecast).toBe(true);
  expect(result.current.forecastData).toBeNull();
  await act(async () => resolveNew({ cells: ["new"] }));
  await waitFor(() => expect(result.current.forecastData.cells).toEqual(["new"]));

  act(() => {
    result.current.setHourOffset(48);
    result.current.setWeatherMode("snow");
    result.current.setHeatmapEnabled(false);
  });
  expect(fetchCorridorForecast).toHaveBeenCalledTimes(2);
  expect(result.current.hourOffset).toBe(48);
  expect(second.recommended_route_id).toBe("second");
});

it("distinguishes dry conditions, trace precipitation and missing observations", () => {
  for (const mode of ["rain", "snow"]) {
    expect(getWeatherCellStyle(mode, null).label).toBe("Data Unavailable");
    expect(getWeatherCellStyle(mode, 0.001).color).not.toBe(getWeatherCellStyle(mode, 0).color);
  }
});
