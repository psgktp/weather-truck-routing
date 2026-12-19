import { CloudRain, CloudSnow, Clock, MapPin, Wind, X } from "lucide-react";
import { getRiskBadgeClass } from "../constants/risk";
import {
  formatDateTimeInZone,
  formatMiles,
  formatWeatherMetric,
} from "../utils/formatters";

export function CheckpointDetailsCard({ checkpoint, activeTimezone, onClose }) {
  if (!checkpoint) return null;

  const weather = checkpoint.weather || {};
  const risk = checkpoint.risk || {};
  const riskLevel = risk.risk_level || "Unknown";

  return (
    <section
      aria-label="Selected checkpoint details"
      className="rounded-lg border border-slate-300 bg-white p-3.5 shadow-md"
    >
      <div className="flex items-start justify-between gap-2 border-b border-slate-100 pb-2">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="inline-flex items-center gap-1 text-xs font-semibold text-[#0f2744]">
              <MapPin className="h-3.5 w-3.5" aria-hidden="true" />
              Checkpoint {checkpoint.checkpoint_id}
            </h3>
            <span
              className={`rounded border px-2 py-0.5 text-[11px] font-semibold ${getRiskBadgeClass(
                riskLevel
              )}`}
            >
              {riskLevel}
            </span>
          </div>
          <p className="mt-0.5 text-[11px] text-slate-500">
            {checkpoint.latitude.toFixed(4)}, {checkpoint.longitude.toFixed(4)}
            {weather.source ? (
              <>
                {" · "}
                <span>
                  Source: <strong className="font-medium text-slate-700">{weather.source}</strong>
                </span>
              </>
            ) : null}
          </p>
        </div>

        <button
          type="button"
          onClick={onClose}
          aria-label="Close checkpoint details"
          className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
        >
          <X className="h-4 w-4" aria-hidden="true" />
        </button>
      </div>

      <div className="mt-2.5 grid grid-cols-2 gap-2 text-xs sm:grid-cols-5">
        <div className="rounded bg-slate-50 p-2">
          <div className="text-[10px] text-slate-500">Distance from Origin</div>
          <div className="font-semibold text-slate-900">
            {formatMiles(checkpoint.distance_from_origin_miles)}
          </div>
        </div>
        <div className="rounded bg-slate-50 p-2">
          <div className="inline-flex items-center gap-1 text-[10px] text-slate-500">
            <Clock className="h-3 w-3" aria-hidden="true" />
            ETA
          </div>
          <div className="font-semibold text-slate-900">
            {formatDateTimeInZone(checkpoint.estimated_arrival_time, activeTimezone)}
          </div>
        </div>
        <div className="rounded bg-slate-50 p-2">
          <div className="inline-flex items-center gap-1 text-[10px] text-slate-500">
            <Wind className="h-3 w-3" aria-hidden="true" />
            Wind Speed
          </div>
          <div className="font-semibold text-slate-900">
            {formatWeatherMetric(weather.wind_speed_mph, "mph", 1)}
          </div>
        </div>
        <div className="rounded bg-slate-50 p-2">
          <div className="inline-flex items-center gap-1 text-[10px] text-slate-500">
            <CloudRain className="h-3 w-3" aria-hidden="true" />
            Rainfall
          </div>
          <div className="font-semibold text-slate-900">
            {formatWeatherMetric(weather.rain_in_hr, "in/hr", 2)}
          </div>
        </div>
        <div className="rounded bg-slate-50 p-2">
          <div className="inline-flex items-center gap-1 text-[10px] text-slate-500">
            <CloudSnow className="h-3 w-3" aria-hidden="true" />
            Snowfall
          </div>
          <div className="font-semibold text-slate-900">
            {formatWeatherMetric(weather.snowfall_in_hr, "in/hr", 2)}
          </div>
        </div>
      </div>

      {Array.isArray(risk.reasons) && risk.reasons.length > 0 ? (
        <div className="mt-2.5 text-xs">
          <p className="text-[11px] font-semibold text-slate-700">
            Contributing Risk Factors
          </p>
          <ul className="mt-1 list-disc space-y-0.5 pl-4 text-slate-700">
            {risk.reasons.map((reason) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  );
}
