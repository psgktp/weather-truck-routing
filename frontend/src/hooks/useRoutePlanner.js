import { useCallback, useEffect, useRef, useState } from "react";
import { planRoutes } from "../services/api";

export function useRoutePlanner() {
  const [planResult, setPlanResult] = useState(null);
  const [selectedRouteId, setSelectedRouteId] = useState(null);
  const [selectedCheckpoint, setSelectedCheckpoint] = useState(null);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState(null);
  const [lastPayload, setLastPayload] = useState(null);
  const [activeTimezone, setActiveTimezone] = useState("UTC");

  const abortRef = useRef(null);
  const isLoadingRef = useRef(false);

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
    };
  }, []);

  const analyzeRoutes = useCallback(async (payload, displayTimezone) => {
    if (isLoadingRef.current) return;

    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    isLoadingRef.current = true;
    setIsLoading(true);
    setError(null);
    setLastPayload(payload);
    if (displayTimezone) {
      setActiveTimezone(displayTimezone);
    }

    try {
      const data = await planRoutes(payload, { signal: controller.signal });
      setPlanResult(data);
      const defaultRouteId =
        data.recommended_route_id || data.routes?.[0]?.route_id || null;
      setSelectedRouteId(defaultRouteId);
      setSelectedCheckpoint(null);
    } catch (err) {
      if (err.name === "AbortError") return;
      setError({
        message: err.message || "Failed to analyze routes.",
        code: err.code || "unknown_error",
        status: err.status || 0,
      });
    } finally {
      isLoadingRef.current = false;
      setIsLoading(false);
    }
  }, []);

  const retry = useCallback(() => {
    if (lastPayload) {
      analyzeRoutes(lastPayload, activeTimezone);
    }
  }, [lastPayload, activeTimezone, analyzeRoutes]);

  const selectRoute = useCallback((routeId) => {
    setSelectedRouteId(routeId);
    setSelectedCheckpoint((prev) =>
      prev && prev.routeId === routeId ? prev : null
    );
  }, []);

  const selectCheckpoint = useCallback((checkpoint, routeId) => {
    if (!checkpoint) {
      setSelectedCheckpoint(null);
      return;
    }
    setSelectedCheckpoint({ ...checkpoint, routeId });
    if (routeId) {
      setSelectedRouteId(routeId);
    }
  }, []);

  return {
    planResult,
    selectedRouteId,
    selectedCheckpoint,
    isLoading,
    error,
    activeTimezone,
    hasLastPayload: Boolean(lastPayload),
    analyzeRoutes,
    retry,
    selectRoute,
    selectCheckpoint,
  };
}
