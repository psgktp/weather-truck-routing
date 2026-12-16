export const RISK_LEVELS = [
  "Low",
  "Moderate",
  "High",
  "Severe",
  "No Travel",
  "Unknown",
];

export const RISK_CONFIG = {
  Low: {
    label: "Low",
    color: "#16a34a",
    badgeClass: "bg-emerald-50 text-emerald-800 border-emerald-300",
    barClass: "bg-green-600",
    dotClass: "bg-green-600",
    description: "Normal operating conditions within thresholds",
  },
  Moderate: {
    label: "Moderate",
    color: "#eab308",
    badgeClass: "bg-amber-50 text-amber-900 border-amber-300",
    barClass: "bg-yellow-500",
    dotClass: "bg-yellow-500",
    description: "Elevated wind or precipitation; maintain caution",
  },
  High: {
    label: "High",
    color: "#f97316",
    badgeClass: "bg-orange-50 text-orange-900 border-orange-300",
    barClass: "bg-orange-500",
    dotClass: "bg-orange-500",
    description: "Significant wind or precipitation hazard",
  },
  Severe: {
    label: "Severe",
    color: "#dc2626",
    badgeClass: "bg-red-50 text-red-900 border-red-300",
    barClass: "bg-red-600",
    dotClass: "bg-red-600",
    description: "Severe weather or load-escalated wind hazard",
  },
  "No Travel": {
    label: "No Travel",
    color: "#581c87",
    badgeClass: "bg-purple-100 text-purple-950 border-purple-400",
    barClass: "bg-purple-900",
    dotClass: "bg-purple-900",
    description: "Route excluded: exceeds safe operating limits",
  },
  Unknown: {
    label: "Unknown",
    color: "#64748b",
    badgeClass: "bg-slate-100 text-slate-800 border-slate-300",
    barClass: "bg-slate-500",
    dotClass: "bg-slate-500",
    description: "Missing weather forecast coverage",
  },
};

export function getRiskColor(level) {
  return (RISK_CONFIG[level] || RISK_CONFIG.Unknown).color;
}

export function getRiskBadgeClass(level) {
  return (RISK_CONFIG[level] || RISK_CONFIG.Unknown).badgeClass;
}

export const CHECKPOINT_INTERVAL_OPTIONS = [
  { value: 10, label: "10 miles (Detailed)" },
  { value: 25, label: "25 miles (Standard)" },
  { value: 50, label: "50 miles (Corridor)" },
];

export const BASE_TIMEZONE_OPTIONS = [
  { value: "America/New_York", label: "Eastern Time (America/New_York)" },
  { value: "America/Chicago", label: "Central Time (America/Chicago)" },
  { value: "America/Denver", label: "Mountain Time (America/Denver)" },
  { value: "America/Phoenix", label: "Arizona Time (America/Phoenix)" },
  { value: "America/Los_Angeles", label: "Pacific Time (America/Los_Angeles)" },
  { value: "America/Anchorage", label: "Alaska Time (America/Anchorage)" },
  { value: "Pacific/Honolulu", label: "Hawaii Time (Pacific/Honolulu)" },
  { value: "UTC", label: "Coordinated Universal Time (UTC)" },
];

export function getTimezoneOptions() {
  let detected = "America/Chicago";
  try {
    detected = Intl.DateTimeFormat().resolvedOptions().timeZone || "America/Chicago";
  } catch {
    detected = "America/Chicago";
  }
  const exists = BASE_TIMEZONE_OPTIONS.some((opt) => opt.value === detected);
  if (exists) {
    return { defaultTz: detected, options: BASE_TIMEZONE_OPTIONS };
  }
  return {
    defaultTz: detected,
    options: [
      { value: detected, label: `Local Browser (${detected})` },
      ...BASE_TIMEZONE_OPTIONS,
    ],
  };
}
