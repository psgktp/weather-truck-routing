import { AlertTriangle, Info, ShieldAlert } from "lucide-react";

export function StatusBanner({
  isLoading,
  error,
  onRetry,
  hasLastPayload,
  planResult,
}) {
  const hasNoTravel = Boolean(
    planResult?.routes?.some((r) => (r.summary?.no_travel_miles || 0) > 0)
  );
  const warnings = planResult?.weather_coverage_warnings || [];
  const fewerRoutes =
    planResult &&
    planResult.returned_route_count > 0 &&
    planResult.returned_route_count < planResult.requested_route_count;
  const noRoutes = planResult && (planResult.routes?.length || 0) === 0;

  return (
    <div className="space-y-2">
      {isLoading ? (
        <div
          role="status"
          aria-live="polite"
          className="flex items-center gap-2 rounded-lg border border-blue-200 bg-blue-50 px-3 py-2.5 text-xs font-medium text-blue-900"
        >
          <span
            className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-blue-700 border-t-transparent"
            aria-hidden="true"
          />
          <span>
            Calculating truck routes, generating checkpoints, and fetching
            hourly weather forecasts...
          </span>
        </div>
      ) : null}

      {error ? (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-red-300 bg-red-50 px-3 py-2.5 text-xs text-red-900"
        >
          <div className="flex items-start gap-2">
            <AlertTriangle
              className="mt-0.5 h-4 w-4 shrink-0 text-red-700"
              aria-hidden="true"
            />
            <span>{error.message}</span>
          </div>
          {hasLastPayload && onRetry ? (
            <button
              type="button"
              onClick={onRetry}
              className="rounded border border-red-400 bg-white px-2.5 py-1 text-xs font-semibold text-red-800 hover:bg-red-100"
            >
              Retry
            </button>
          ) : null}
        </div>
      ) : null}

      {noRoutes ? (
        <div
          role="alert"
          className="flex items-start gap-2 rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-950"
        >
          <AlertTriangle
            className="mt-0.5 h-4 w-4 shrink-0 text-amber-700"
            aria-hidden="true"
          />
          <span>No truck routes were returned for these locations.</span>
        </div>
      ) : null}

      {fewerRoutes ? (
        <div
          role="status"
          className="flex items-start gap-2 rounded-lg border border-slate-300 bg-slate-100 px-3 py-2 text-xs text-slate-800"
        >
          <Info
            className="mt-0.5 h-4 w-4 shrink-0 text-slate-600"
            aria-hidden="true"
          />
          <span>{planResult.message}</span>
        </div>
      ) : null}

      {planResult?.metadata?.fallback_used ? (
        <div
          role="status"
          className="flex items-start gap-2 rounded-lg border border-sky-200 bg-sky-50 px-3 py-2 text-xs text-sky-950"
        >
          <Info
            className="mt-0.5 h-4 w-4 shrink-0 text-sky-700"
            aria-hidden="true"
          />
          <span>
            Weather source notice: Primary provider (Open-Meteo) was unavailable;
            checkpoint forecasts were supplied by{" "}
            <strong>
              {(planResult.metadata.weather_sources || ["Visual Crossing"]).join(" & ")}
            </strong>
            .
          </span>
        </div>
      ) : null}

      {hasNoTravel ? (
        <div
          role="alert"
          className="flex items-start gap-2 rounded-lg border border-purple-400 bg-purple-100 px-3 py-2 text-xs font-medium text-purple-950"
        >
          <ShieldAlert
            className="mt-0.5 h-4 w-4 shrink-0 text-purple-900"
            aria-hidden="true"
          />
          <span>
            No Travel alert: One or more routes contain wind or precipitation
            exceeding safe operating thresholds and are excluded from
            recommendation.
          </span>
        </div>
      ) : null}

      {warnings.length > 0 ? (
        <div
          role="status"
          className="flex items-start gap-2 rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-950"
        >
          <AlertTriangle
            className="mt-0.5 h-4 w-4 shrink-0 text-amber-700"
            aria-hidden="true"
          />
          <div>
            <p className="font-semibold">Incomplete Weather Coverage Warning</p>
            <ul className="mt-0.5 list-disc pl-4">
              {warnings.map((w) => (
                <li key={w}>{w}</li>
              ))}
            </ul>
          </div>
        </div>
      ) : null}
    </div>
  );
}
