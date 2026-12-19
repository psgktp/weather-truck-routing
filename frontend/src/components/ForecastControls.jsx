import {
  AlertTriangle,
  CloudRain,
  CloudSnow,
  Eye,
  EyeOff,
  Loader2,
  RefreshCw,
  Wind,
} from "lucide-react";
import {
  WEATHER_LEGENDS,
  WEATHER_MODES,
  WEATHER_UNKNOWN_STYLE,
} from "../constants/weather";
import { formatDateTimeInZone } from "../utils/formatters";

const MODE_ICONS = {
  wind: Wind,
  rain: CloudRain,
  snow: CloudSnow,
};

export function ForecastControls({
  planResult,
  forecastData,
  isLoadingForecast,
  forecastError,
  heatmapEnabled,
  onToggleHeatmap,
  weatherMode,
  onChangeWeatherMode,
  hourOffset,
  onChangeHourOffset,
  activeTimezone,
  onRetry,
}) {
  if (!planResult || (planResult.routes?.length || 0) === 0) {
    return null;
  }

  const timestamps = forecastData?.timestamps || [];
  const currentTimestamp = timestamps[hourOffset] || planResult.request?.departure_time;
  const referenceTimestamp = forecastData?.reference_time || planResult.request?.departure_time;

  const legend = WEATHER_LEGENDS[weatherMode] || WEATHER_LEGENDS.wind;
  const cells = forecastData?.cells || [];

  const frameValues = cells.map((c) => c[weatherMode]?.[hourOffset] ?? null);
  const validValues = frameValues.filter((v) => typeof v === "number");
  const missingCount = frameValues.length - validValues.length;
  const maxVal = validValues.length > 0 ? Math.max(...validValues) : null;
  const minVal = validValues.length > 0 ? Math.min(...validValues) : null;

  return (
    <section
      aria-label="0 to 48 hour corridor weather forecast controls"
      className="rounded-lg border border-slate-200 bg-white p-3.5 shadow-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-2.5">
        <div>
          <h2 className="text-sm font-semibold text-[#0f2744]">
            Corridor Weather Heatmap (0–48h Forecast)
          </h2>
          <p className="text-[11px] text-slate-500">
            Reference (Hour 0): Trip Departure{" "}
            <span className="font-medium text-slate-700">
              {formatDateTimeInZone(referenceTimestamp, activeTimezone)}
            </span>
            {forecastData?.source ? (
              <>
                {" · "}
                <span>
                  Source: <strong className="font-medium text-slate-700">{forecastData.source}</strong>
                </span>
              </>
            ) : null}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {/* Weather Variable Selector */}
          <div
            role="group"
            aria-label="Weather overlay variable"
            className="inline-flex rounded-md border border-slate-300 bg-slate-50 p-0.5"
          >
            {WEATHER_MODES.map((m) => {
              const Icon = MODE_ICONS[m.id];
              const active = weatherMode === m.id;
              return (
                <button
                  key={m.id}
                  type="button"
                  onClick={() => onChangeWeatherMode(m.id)}
                  aria-pressed={active}
                  className={`inline-flex items-center gap-1 rounded px-2.5 py-1 text-xs font-medium transition-colors ${
                    active
                      ? "bg-[#0f2744] text-white shadow-2xs"
                      : "text-slate-700 hover:bg-slate-200/70"
                  }`}
                >
                  <Icon className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{m.label}</span>
                </button>
              );
            })}
          </div>

          {/* Toggle Overlay */}
          <button
            type="button"
            onClick={() => onToggleHeatmap(!heatmapEnabled)}
            aria-pressed={heatmapEnabled}
            className={`inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1.5 text-xs font-medium transition-colors ${
              heatmapEnabled
                ? "border-slate-300 bg-white text-slate-800 hover:bg-slate-50"
                : "border-slate-300 bg-slate-100 text-slate-600 hover:bg-slate-200"
            }`}
          >
            {heatmapEnabled ? (
              <>
                <Eye className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Overlay On</span>
              </>
            ) : (
              <>
                <EyeOff className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Overlay Off</span>
              </>
            )}
          </button>
        </div>
      </div>

      {/* Loading / Error States */}
      {isLoadingForecast ? (
        <div
          role="status"
          className="mt-2.5 flex items-center gap-2 rounded-md border border-blue-200 bg-blue-50 px-3 py-2 text-xs text-blue-900"
        >
          <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
          <span>Fetching 49 hourly corridor forecast frames...</span>
        </div>
      ) : null}

      {forecastError ? (
        <div
          role="alert"
          className="mt-2.5 flex flex-wrap items-center justify-between gap-2 rounded-md border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-900"
        >
          <div className="flex items-start gap-2">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-red-700" aria-hidden="true" />
            <span>
              Weather heatmap unavailable: {forecastError.message} Route
              comparison and recommendations remain active.
            </span>
          </div>
          {onRetry ? (
            <button
              type="button"
              onClick={onRetry}
              className="inline-flex items-center gap-1 rounded border border-red-400 bg-white px-2.5 py-1 text-xs font-semibold text-red-800 hover:bg-red-100"
            >
              <RefreshCw className="h-3 w-3" aria-hidden="true" />
              <span>Retry</span>
            </button>
          ) : null}
        </div>
      ) : null}

      {/* Timeline Slider & Dynamic Legend */}
      {forecastData && !forecastError ? (
        <div className="mt-3 space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <div>
              <span className="font-semibold text-[#0f2744]">
                Forecast +{hourOffset}h:
              </span>{" "}
              <span className="font-medium text-slate-900">
                {formatDateTimeInZone(currentTimestamp, activeTimezone)}
              </span>
            </div>

            <div className="text-[11px] text-slate-600">
              {validValues.length > 0 ? (
                <span>
                  Corridor range:{" "}
                  <strong className="text-slate-900">
                    {minVal.toFixed(weatherMode === "wind" ? 1 : 2)}–
                    {maxVal.toFixed(weatherMode === "wind" ? 1 : 2)} {legend.unit}
                  </strong>
                  {" · "}
                  {forecastData.sampling?.sample_count} grid cells (~
                  {forecastData.sampling?.approx_resolution_miles} mi)
                </span>
              ) : (
                <span className="font-medium text-amber-800">
                  No valid forecast data for Hour +{hourOffset}
                </span>
              )}
            </div>
          </div>

          <div>
            <label htmlFor="forecast-hour-slider" className="sr-only">
              Forecast hour offset from departure (0 to 48 hours)
            </label>
            <input
              id="forecast-hour-slider"
              type="range"
              min={0}
              max={48}
              step={1}
              value={hourOffset}
              onChange={(e) => onChangeHourOffset(Number(e.target.value))}
              className="h-2 w-full cursor-pointer accent-[#0f2744]"
            />
            <div className="mt-1 flex justify-between text-[10px] font-medium text-slate-500">
              <span>+0h (Dep)</span>
              <span>+12h</span>
              <span>+24h</span>
              <span>+36h</span>
              <span>+48h</span>
            </div>
          </div>

          {/* Dedicated Quantitative Weather Legend (separate from Route Risk Legend) */}
          <div
            aria-label={`${legend.title} legend`}
            className="rounded-md border border-slate-200 bg-slate-50 px-2.5 py-2"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-[11px] font-semibold text-slate-700">
                {legend.title}
              </span>
              <span className="text-[10px] text-slate-500">
                Cell-center forecasts for +{hourOffset}h. Route risk uses checkpoint ETAs.
              </span>
            </div>
            <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-slate-700">
              {legend.buckets.map((b) => (
                <span key={b.label} className="inline-flex items-center gap-1.5">
                  <span
                    className="h-3 w-4 rounded-xs border border-slate-300"
                    style={{
                      backgroundColor: b.color,
                      opacity: Math.max(0.45, b.opacity),
                    }}
                    aria-hidden="true"
                  />
                  <span>{b.label}</span>
                </span>
              ))}
              <span className="inline-flex items-center gap-1.5">
                <span
                  className="h-3 w-4 rounded-xs border border-slate-400"
                  style={{
                    backgroundColor: WEATHER_UNKNOWN_STYLE.color,
                    opacity: 0.7,
                  }}
                  aria-hidden="true"
                />
                <span>{WEATHER_UNKNOWN_STYLE.label}</span>
              </span>
            </div>
          </div>

          {/* Availability Warnings */}
          {missingCount > 0 || (forecastData.warnings?.length || 0) > 0 ? (
            <div
              role="status"
              className="flex items-start gap-2 rounded-md border border-amber-300 bg-amber-50 px-2.5 py-1.5 text-[11px] text-amber-950"
            >
              <AlertTriangle
                className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-700"
                aria-hidden="true"
              />
              <div>
                {missingCount > 0 ? (
                  <span>
                    {missingCount} of {cells.length} corridor cells lack forecast
                    coverage at Hour +{hourOffset} (shown as Data Unavailable).{" "}
                  </span>
                ) : null}
                {(forecastData.warnings || []).map((w) => (
                  <span key={w}>{w} </span>
                ))}
              </div>
            </div>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
