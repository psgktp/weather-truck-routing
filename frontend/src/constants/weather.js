export const WEATHER_MODES = [
  { id: "wind", label: "Wind", unit: "mph" },
  { id: "rain", label: "Rain", unit: "in/hr" },
  { id: "snow", label: "Snow", unit: "in/hr" },
];

export const WEATHER_UNKNOWN_STYLE = {
  color: "#94a3b8",
  opacity: 0.38,
  label: "Data Unavailable",
};

export const WEATHER_LEGENDS = {
  wind: {
    title: "Wind Speed (mph)",
    unit: "mph",
    buckets: [
      { label: "< 15", min: 0, max: 15, color: "#bae6fd", opacity: 0.28 },
      { label: "15 to <25", min: 15, max: 25, color: "#38bdf8", opacity: 0.42 },
      { label: "25 to <35", min: 25, max: 35, color: "#2563eb", opacity: 0.52 },
      { label: "35 to <45", min: 35, max: 45, color: "#7c3aed", opacity: 0.6 },
      { label: "≥ 45", min: 45, max: Infinity, color: "#a21caf", opacity: 0.68 },
    ],
  },
  rain: {
    title: "Rainfall Rate (in/hr)",
    unit: "in/hr",
    buckets: [
      { label: "0 (Dry)", min: 0, max: 0, color: "#e0f2fe", opacity: 0.12 },
      { label: ">0 to <0.10", min: 0, max: 0.1, color: "#67e8f9", opacity: 0.4 },
      { label: "0.10 to <0.25", min: 0.1, max: 0.25, color: "#06b6d4", opacity: 0.52 },
      { label: "0.25 to <0.50", min: 0.25, max: 0.5, color: "#0284c7", opacity: 0.62 },
      { label: "≥ 0.50", min: 0.5, max: Infinity, color: "#1e3a8a", opacity: 0.72 },
    ],
  },
  snow: {
    title: "Snowfall Rate (in/hr)",
    unit: "in/hr",
    buckets: [
      { label: "0 (None)", min: 0, max: 0, color: "#f1f5f9", opacity: 0.12 },
      { label: ">0 to <0.50", min: 0, max: 0.5, color: "#c7d2fe", opacity: 0.42 },
      { label: "0.50 to <1.00", min: 0.5, max: 1.0, color: "#818cf8", opacity: 0.54 },
      { label: "1.00 to <2.00", min: 1.0, max: 2.0, color: "#6366f1", opacity: 0.64 },
      { label: "≥ 2.00", min: 2.0, max: Infinity, color: "#4338ca", opacity: 0.74 },
    ],
  },
};

export function getWeatherCellStyle(mode, value) {
  if (!Number.isFinite(value) || value < 0) {
    return WEATHER_UNKNOWN_STYLE;
  }
  const legend = WEATHER_LEGENDS[mode] || WEATHER_LEGENDS.wind;
  for (const bucket of legend.buckets) {
    if (value < bucket.max || (bucket.max === 0 && value === 0)) {
      return {
        color: bucket.color,
        opacity: bucket.opacity,
        label: bucket.label,
      };
    }
  }
  const last = legend.buckets[legend.buckets.length - 1];
  return { color: last.color, opacity: last.opacity, label: last.label };
}
