import { useCallback, useEffect, useRef, useState } from "react";
import { downsampleCoordinates, fetchCorridorForecast } from "../services/api";

export function useCorridorForecast(planResult) {
  const [forecastData, setForecastData] = useState(null);
  const [isLoadingForecast, setIsLoadingForecast] = useState(false);
  const [forecastError, setForecastError] = useState(null);
  const [heatmapEnabled, setHeatmapEnabled] = useState(true);
  const [weatherMode, setWeatherMode] = useState("wind");
  const [hourOffset, setHourOffset] = useState(0);

  const abortRef = useRef(null);
  const lastRequestRef = useRef(null);

  const loadForecast = useCallback(async (payload) => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    lastRequestRef.current = payload;
    setForecastData(null);
    setIsLoadingForecast(true);
    setForecastError(null);

    try {
      const data = await fetchCorridorForecast(payload, {
        signal: controller.signal,
      });
      if (controller.signal.aborted) return;
      setForecastData(data);
      setHourOffset(0);
    } catch (err) {
      if (controller.signal.aborted || err.name === "AbortError") return;
      setForecastData(null);
      setForecastError({
        message:
          err.message || "Unable to load 0–48 hour corridor weather forecast.",
      });
    } finally {
      if (!controller.signal.aborted) setIsLoadingForecast(false);
    }
  }, []);

  useEffect(() => {
    const routes = planResult?.routes;
    const referenceTime = planResult?.request?.departure_time;

    if (!routes || routes.length === 0 || !referenceTime) {
      abortRef.current?.abort();
      setForecastData(null);
      setForecastError(null);
      setIsLoadingForecast(false);
      lastRequestRef.current = null;
      return;
    }

    const payload = {
      reference_time: referenceTime,
      routes: routes.map((r) => ({
        route_id: r.route_id,
        coordinates: downsampleCoordinates(r.geometry?.coordinates || [], 150),
      })),
    };

    loadForecast(payload);

    return () => {
      abortRef.current?.abort();
    };
  }, [planResult, loadForecast]);

  const retryForecast = useCallback(() => {
    if (lastRequestRef.current) {
      loadForecast(lastRequestRef.current);
    }
  }, [loadForecast]);

  return {
    forecastData,
    isLoadingForecast,
    forecastError,
    heatmapEnabled,
    setHeatmapEnabled,
    weatherMode,
    setWeatherMode,
    hourOffset,
    setHourOffset,
    retryForecast,
  };
}
