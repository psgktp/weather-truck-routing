export function formatDateTimeInZone(isoString, timeZone = "UTC") {
  if (!isoString) return "—";
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return isoString;
  try {
    return new Intl.DateTimeFormat("en-US", {
      timeZone,
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
      timeZoneName: "short",
    }).format(date);
  } catch {
    return date.toISOString();
  }
}

export function formatMiles(miles) {
  if (typeof miles !== "number" || Number.isNaN(miles)) return "—";
  return `${miles.toLocaleString("en-US", {
    minimumFractionDigits: 1,
    maximumFractionDigits: 1,
  })} mi`;
}

export function formatRiskScore(score) {
  if (typeof score !== "number" || Number.isNaN(score)) return "N/A";
  return score.toFixed(2);
}

export function formatWeatherMetric(value, unit, digits = 1) {
  if (typeof value !== "number" || Number.isNaN(value)) return "Unavailable";
  return `${value.toFixed(digits)} ${unit}`;
}
