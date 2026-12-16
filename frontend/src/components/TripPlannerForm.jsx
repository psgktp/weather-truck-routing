import { useMemo, useState } from "react";
import { ArrowUpDown, Loader2, Navigation } from "lucide-react";
import {
  CHECKPOINT_INTERVAL_OPTIONS,
  getTimezoneOptions,
} from "../constants/risk";
import {
  buildIsoWithTimezone,
  getDefaultDepartureFields,
  validateTripForm,
} from "../utils/validation";
import { LocationAutocomplete } from "./LocationAutocomplete";

export function TripPlannerForm({ onSubmit, isLoading }) {
  const { defaultTz, options: tzOptions } = useMemo(() => getTimezoneOptions(), []);
  const defaultDeparture = useMemo(
    () => getDefaultDepartureFields(defaultTz),
    [defaultTz]
  );

  const [origin, setOrigin] = useState(null);
  const [destination, setDestination] = useState(null);
  const [departureDate, setDepartureDate] = useState(defaultDeparture.date);
  const [departureTime, setDepartureTime] = useState(defaultDeparture.time);
  const [departureTimeZone, setDepartureTimeZone] = useState(defaultTz);
  const [loadWeightLbs, setLoadWeightLbs] = useState("35000");
  const [checkpointIntervalMiles, setCheckpointIntervalMiles] = useState(25);
  const [errors, setErrors] = useState({});

  const resolvedIsoPreview = useMemo(
    () => buildIsoWithTimezone(departureDate, departureTime, departureTimeZone),
    [departureDate, departureTime, departureTimeZone]
  );

  const handleSwapLocations = () => {
    setOrigin(destination);
    setDestination(origin);
    setErrors((prev) => ({ ...prev, origin: undefined, destination: undefined }));
  };

  const handleSubmit = (e) => {
    e.preventDefault();
    if (isLoading) return;

    const result = validateTripForm({
      origin,
      destination,
      departureDate,
      departureTime,
      departureTimeZone,
      loadWeightLbs,
      checkpointIntervalMiles,
    });

    if (!result.valid) {
      setErrors(result.errors);
      return;
    }

    setErrors({});
    onSubmit(result.payload, departureTimeZone);
  };

  return (
    <form
      onSubmit={handleSubmit}
      noValidate
      className="space-y-3 rounded-lg border border-slate-200 bg-white p-3.5 shadow-xs"
      aria-label="Trip planning parameters"
    >
      <div className="flex items-center justify-between border-b border-slate-100 pb-2">
        <h2 className="text-sm font-semibold text-[#0f2744]">Trip Parameters</h2>
        <button
          type="button"
          onClick={handleSwapLocations}
          disabled={isLoading || (!origin && !destination)}
          className="inline-flex items-center gap-1 rounded border border-slate-200 px-2 py-0.5 text-[11px] font-medium text-slate-600 hover:bg-slate-50 disabled:opacity-40"
          title="Swap origin and destination"
        >
          <ArrowUpDown className="h-3 w-3" aria-hidden="true" />
          <span>Swap</span>
        </button>
      </div>

      <LocationAutocomplete
        id="origin-input"
        label="Origin"
        placeholder="Search city or address (e.g. Chicago, IL)"
        value={origin}
        onSelect={(loc) => {
          setOrigin(loc);
          setErrors((prev) => ({ ...prev, origin: undefined }));
        }}
        error={errors.origin}
        disabled={isLoading}
      />

      <LocationAutocomplete
        id="destination-input"
        label="Destination"
        placeholder="Search city or address (e.g. Indianapolis, IN)"
        value={destination}
        onSelect={(loc) => {
          setDestination(loc);
          setErrors((prev) => ({ ...prev, destination: undefined }));
        }}
        error={errors.destination}
        disabled={isLoading}
      />

      <div className="grid grid-cols-2 gap-2.5">
        <div>
          <label
            htmlFor="departure-date"
            className="mb-1 block text-xs font-semibold text-slate-700"
          >
            Departure Date
          </label>
          <input
            id="departure-date"
            type="date"
            value={departureDate}
            onChange={(e) => {
              setDepartureDate(e.target.value);
              setErrors((prev) => ({ ...prev, departure: undefined }));
            }}
            disabled={isLoading}
            className="w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900 focus:border-[#1e3a8a]"
          />
        </div>
        <div>
          <label
            htmlFor="departure-time"
            className="mb-1 block text-xs font-semibold text-slate-700"
          >
            Departure Time
          </label>
          <input
            id="departure-time"
            type="time"
            value={departureTime}
            onChange={(e) => {
              setDepartureTime(e.target.value);
              setErrors((prev) => ({ ...prev, departure: undefined }));
            }}
            disabled={isLoading}
            className="w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900 focus:border-[#1e3a8a]"
          />
        </div>
      </div>

      <div>
        <label
          htmlFor="departure-timezone"
          className="mb-1 block text-xs font-semibold text-slate-700"
        >
          Departure Timezone
        </label>
        <select
          id="departure-timezone"
          value={departureTimeZone}
          onChange={(e) => {
            setDepartureTimeZone(e.target.value);
            setErrors((prev) => ({ ...prev, departure: undefined }));
          }}
          disabled={isLoading}
          className="w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900 focus:border-[#1e3a8a]"
        >
          {tzOptions.map((tz) => (
            <option key={tz.value} value={tz.value}>
              {tz.label}
            </option>
          ))}
        </select>
        {resolvedIsoPreview ? (
          <p className="mt-1 text-[11px] text-slate-500">
            Explicit departure timestamp:{" "}
            <span className="font-mono text-slate-700">{resolvedIsoPreview}</span>
          </p>
        ) : null}
        {errors.departure ? (
          <p className="mt-1 text-xs text-red-700" role="alert">
            {errors.departure}
          </p>
        ) : null}
      </div>

      <div>
        <label
          htmlFor="load-weight"
          className="mb-1 block text-xs font-semibold text-slate-700"
        >
          Cargo Load Weight (lbs)
        </label>
        <input
          id="load-weight"
          type="number"
          min="0"
          max="150000"
          step="100"
          value={loadWeightLbs}
          onChange={(e) => {
            setLoadWeightLbs(e.target.value);
            setErrors((prev) => ({ ...prev, loadWeight: undefined }));
          }}
          disabled={isLoading}
          placeholder="0 for empty truck"
          className={`w-full rounded-md border bg-white px-2.5 py-1.5 text-sm text-slate-900 ${
            errors.loadWeight
              ? "border-red-500"
              : "border-slate-300 focus:border-[#1e3a8a]"
          }`}
        />
        <p className="mt-1 text-[11px] text-slate-500">
          Thresholds apply strictly above 30,000 lb (45–55 mph wind) and 40,000 lb
          (35–45 mph wind).
        </p>
        {errors.loadWeight ? (
          <p className="mt-1 text-xs text-red-700" role="alert">
            {errors.loadWeight}
          </p>
        ) : null}
      </div>

      <fieldset>
        <legend className="mb-1 block text-xs font-semibold text-slate-700">
          Checkpoint Interval
        </legend>
        <div className="grid grid-cols-3 gap-1.5">
          {CHECKPOINT_INTERVAL_OPTIONS.map((opt) => {
            const active = checkpointIntervalMiles === opt.value;
            return (
              <button
                key={opt.value}
                type="button"
                disabled={isLoading}
                onClick={() => {
                  setCheckpointIntervalMiles(opt.value);
                  setErrors((prev) => ({ ...prev, checkpointInterval: undefined }));
                }}
                aria-pressed={active}
                className={`rounded-md border px-2 py-1.5 text-xs font-medium transition-colors ${
                  active
                    ? "border-[#0f2744] bg-[#0f2744] text-white"
                    : "border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
                }`}
              >
                {opt.value} mi
              </button>
            );
          })}
        </div>
        {errors.checkpointInterval ? (
          <p className="mt-1 text-xs text-red-700" role="alert">
            {errors.checkpointInterval}
          </p>
        ) : null}
      </fieldset>

      <button
        type="submit"
        disabled={isLoading}
        className="inline-flex w-full items-center justify-center gap-2 rounded-md bg-[#0f2744] px-4 py-2 text-sm font-semibold text-white transition-colors hover:bg-[#17365d] disabled:cursor-not-allowed disabled:bg-slate-400"
      >
        {isLoading ? (
          <>
            <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
            <span>Analyzing Routes &amp; Weather...</span>
          </>
        ) : (
          <>
            <Navigation className="h-4 w-4" aria-hidden="true" />
            <span>Analyze Routes</span>
          </>
        )}
      </button>
    </form>
  );
}
