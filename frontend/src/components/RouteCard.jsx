import { CheckCircle2, Clock, CloudOff, Route as RouteIcon } from "lucide-react";
import { RISK_CONFIG, RISK_LEVELS, getRiskBadgeClass } from "../constants/risk";
import { formatDateTimeInZone, formatMiles, formatRiskScore } from "../utils/formatters";

const SUMMARY_KEYS = {
  Low: "low_risk_miles",
  Moderate: "moderate_risk_miles",
  High: "high_risk_miles",
  Severe: "severe_risk_miles",
  "No Travel": "no_travel_miles",
  Unknown: "unknown_risk_miles",
};

export function RouteCard({
  route,
  isSelected,
  isRecommended,
  rankInfo,
  activeTimezone,
  onSelect,
}) {
  const s = route.summary;
  const totalDist = s.total_distance_miles || 0;

  return (
    <button
      type="button"
      onClick={() => onSelect(route.route_id)}
      aria-pressed={isSelected}
      className={`w-full rounded-lg border p-3 text-left transition-all ${
        isSelected
          ? "border-[#0f2744] bg-slate-50 ring-2 ring-[#0f2744]/20"
          : "border-slate-200 bg-white hover:border-slate-300 hover:bg-slate-50/60"
      }`}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="inline-flex items-center gap-1 text-sm font-semibold text-[#0f2744]">
            <RouteIcon className="h-3.5 w-3.5" aria-hidden="true" />
            {route.route_id}
          </span>
          <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-slate-600">
            {route.is_primary ? "Primary" : "Alternative"}
          </span>
          {rankInfo?.rank ? (
            <span className="rounded bg-slate-200 px-1.5 py-0.5 text-[10px] font-semibold text-slate-800">
              Rank #{rankInfo.rank}
            </span>
          ) : null}
          {isRecommended ? (
            <span className="inline-flex items-center gap-1 rounded-full bg-emerald-700 px-2 py-0.5 text-[10px] font-semibold text-white">
              <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
              Recommended
            </span>
          ) : null}
        </div>

        <span
          className={`inline-flex items-center rounded border px-2 py-0.5 text-[11px] font-semibold ${getRiskBadgeClass(
            s.overall_max_risk_level
          )}`}
        >
          Max Risk: {s.overall_max_risk_level}
        </span>
      </div>

      <div className="mt-2 grid grid-cols-3 gap-2 text-xs">
        <div>
          <div className="text-[11px] text-slate-500">Distance</div>
          <div className="font-semibold text-slate-900">
            {formatMiles(s.total_distance_miles)}
          </div>
        </div>
        <div>
          <div className="text-[11px] text-slate-500">Duration</div>
          <div className="font-semibold text-slate-900">{s.duration_formatted}</div>
        </div>
        <div>
          <div className="text-[11px] text-slate-500">Avg Risk</div>
          <div className="font-semibold text-slate-900">
            {formatRiskScore(s.distance_weighted_average_risk)}
          </div>
        </div>
      </div>

      <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-600">
        <span className="inline-flex items-center gap-1">
          <Clock className="h-3 w-3 text-slate-400" aria-hidden="true" />
          ETA: {formatDateTimeInZone(s.estimated_arrival_time, activeTimezone)}
        </span>
        <span
          className={`inline-flex items-center gap-1 font-medium ${
            s.weather_coverage_complete ? "text-emerald-700" : "text-amber-700"
          }`}
        >
          {!s.weather_coverage_complete ? (
            <CloudOff className="h-3 w-3" aria-hidden="true" />
          ) : null}
          Weather:{" "}
          {s.weather_coverage_complete
            ? `Complete (${s.weather_coverage_percent}%)`
            : `Incomplete (${s.weather_coverage_percent}%)`}
        </span>
      </div>

      <div className="mt-2.5 grid grid-cols-3 gap-1.5 rounded bg-slate-100/80 px-2 py-1.5 text-[11px]">
        <div>
          <span className="text-slate-500">Severe: </span>
          <span className="font-semibold text-red-700">
            {formatMiles(s.severe_risk_miles)}
          </span>
        </div>
        <div>
          <span className="text-slate-500">High: </span>
          <span className="font-semibold text-orange-700">
            {formatMiles(s.high_risk_miles)}
          </span>
        </div>
        <div>
          <span className="text-slate-500">No Travel: </span>
          <span className="font-semibold text-purple-900">
            {formatMiles(s.no_travel_miles)}
          </span>
        </div>
      </div>

      {/* Proportional risk-distance breakdown */}
      <div className="mt-2.5">
        <div
          className="flex h-2 w-full overflow-hidden rounded-full bg-slate-200"
          role="img"
          aria-label={`Risk distance breakdown for ${route.route_id}`}
        >
          {RISK_LEVELS.map((level) => {
            const miles = s[SUMMARY_KEYS[level]] || 0;
            if (miles <= 0 || totalDist <= 0) return null;
            const pct = (miles / totalDist) * 100;
            return (
              <div
                key={level}
                style={{ width: `${pct}%` }}
                className={RISK_CONFIG[level].barClass}
                title={`${level}: ${miles.toFixed(1)} mi (${pct.toFixed(0)}%)`}
              />
            );
          })}
        </div>
        <div className="mt-1.5 flex flex-wrap gap-x-2.5 gap-y-0.5 text-[10px] text-slate-600">
          {RISK_LEVELS.map((level) => {
            const miles = s[SUMMARY_KEYS[level]] || 0;
            if (miles <= 0) return null;
            return (
              <span key={level} className="inline-flex items-center gap-1">
                <span
                  className={`h-2 w-2 rounded-full ${RISK_CONFIG[level].dotClass}`}
                  aria-hidden="true"
                />
                <span>
                  {level}: {miles.toFixed(1)} mi
                </span>
              </span>
            );
          })}
        </div>
      </div>
    </button>
  );
}
