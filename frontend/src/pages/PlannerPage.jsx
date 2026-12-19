import { useEffect, useState } from "react";
import { CheckpointDetailsCard } from "../components/CheckpointDetailsCard";
import { ForecastControls } from "../components/ForecastControls";
import { Header } from "../components/Header";
import { RecommendationPanel } from "../components/RecommendationPanel";
import { RouteComparisonList } from "../components/RouteComparisonList";
import { StatusBanner } from "../components/StatusBanner";
import { TripPlannerForm } from "../components/TripPlannerForm";
import { useCorridorForecast } from "../hooks/useCorridorForecast";
import { useRoutePlanner } from "../hooks/useRoutePlanner";
import { RouteMap } from "../map/RouteMap";
import { checkHealth } from "../services/api";

export function PlannerPage() {
  const [healthStatus, setHealthStatus] = useState("checking");
  const {
    planResult,
    selectedRouteId,
    selectedCheckpoint,
    isLoading,
    error,
    activeTimezone,
    hasLastPayload,
    analyzeRoutes,
    retry,
    selectRoute,
    selectCheckpoint,
  } = useRoutePlanner();

  const {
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
  } = useCorridorForecast(planResult);

  useEffect(() => {
    let active = true;
    checkHealth()
      .then((res) => {
        if (active) setHealthStatus(res?.status === "ok" ? "ok" : "error");
      })
      .catch(() => {
        if (active) setHealthStatus("error");
      });
    return () => {
      active = false;
    };
  }, []);

  return (
    <div className="flex min-h-screen flex-col bg-slate-50 text-slate-900">
      <Header healthStatus={healthStatus} />

      <main className="mx-auto w-full max-w-[1600px] flex-1 px-3 py-3 sm:px-6 sm:py-4">
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
          {/* Left column: Trip parameters + Recommendation + Route Cards */}
          <aside className="space-y-3 lg:col-span-5 xl:col-span-4">
            <TripPlannerForm onSubmit={analyzeRoutes} isLoading={isLoading} />

            <StatusBanner
              isLoading={isLoading}
              error={error}
              onRetry={retry}
              hasLastPayload={hasLastPayload}
              planResult={planResult}
            />

            <RecommendationPanel planResult={planResult} />

            <RouteComparisonList
              planResult={planResult}
              selectedRouteId={selectedRouteId}
              activeTimezone={activeTimezone}
              onSelectRoute={selectRoute}
            />
          </aside>

          {/* Right column: Primary Map + 0-48h Forecast Controls + Selected Checkpoint Inspector */}
          <section
            aria-label="Route map and checkpoint inspection"
            className="space-y-3 lg:col-span-7 xl:col-span-8"
          >
            <RouteMap
              planResult={planResult}
              selectedRouteId={selectedRouteId}
              selectedCheckpoint={selectedCheckpoint}
              forecastData={forecastData}
              heatmapEnabled={heatmapEnabled}
              weatherMode={weatherMode}
              hourOffset={hourOffset}
              onSelectRoute={selectRoute}
              onSelectCheckpoint={selectCheckpoint}
            />

            <ForecastControls
              planResult={planResult}
              forecastData={forecastData}
              isLoadingForecast={isLoadingForecast}
              forecastError={forecastError}
              heatmapEnabled={heatmapEnabled}
              onToggleHeatmap={setHeatmapEnabled}
              weatherMode={weatherMode}
              onChangeWeatherMode={setWeatherMode}
              hourOffset={hourOffset}
              onChangeHourOffset={setHourOffset}
              activeTimezone={activeTimezone}
              onRetry={retryForecast}
            />

            <CheckpointDetailsCard
              checkpoint={selectedCheckpoint}
              activeTimezone={activeTimezone}
              onClose={() => selectCheckpoint(null)}
            />

            {planResult && !selectedCheckpoint ? (
              <div className="rounded-md border border-slate-200 bg-white px-3 py-2 text-xs text-slate-600">
                Click any checkpoint circle on the map to inspect wind speed,
                rainfall, snowfall, ETA, and risk classification reasons.
              </div>
            ) : null}
          </section>
        </div>
        {(() => {
          const allSources = new Set([
            ...(planResult?.metadata?.weather_sources || []),
            ...(forecastData?.metadata?.weather_sources || []),
          ]);
          const hasVC = allSources.has("Visual Crossing");
          const hasOM = allSources.size === 0 || allSources.has("Open-Meteo");
          return (
            <p className="mt-3 text-xs text-slate-600">
              Routing and address data © <a className="underline" href="https://www.tomtom.com/">TomTom</a>.
              {hasOM ? (
                <>
                  {" "}Forecast data by <a className="underline" href="https://open-meteo.com/">Open-Meteo</a>
                  {" "}(<a className="underline" href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>)
                </>
              ) : null}
              {hasVC ? (
                <>
                  {hasOM ? "; fallback forecast" : " Forecast"} data powered by{" "}
                  <a className="underline" href="https://www.visualcrossing.com/">Visual Crossing</a>
                </>
              ) : null}
              , converted to US units and sampled by this planner.
            </p>
          );
        })()}
      </main>
    </div>
  );
}
