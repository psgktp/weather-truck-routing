const API_BASE_URL = (
  import.meta.env.VITE_API_BASE_URL || "http://127.0.0.1:8000"
).replace(/\/+$/, "");

export class ApiError extends Error {
  constructor(message, { status = 0, code = "network_error", details = null } = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

function extractErrorMessage(data, fallbackStatus) {
  if (!data || typeof data !== "object") {
    return `Request failed with status ${fallbackStatus}.`;
  }
  if (data.details && typeof data.details === "object") {
    const firstKey = Object.keys(data.details)[0];
    if (firstKey) {
      const val = data.details[firstKey];
      const msg = Array.isArray(val) ? val[0] : typeof val === "string" ? val : JSON.stringify(val);
      if (msg) return `${data.message || "Validation error"} (${msg})`;
    }
  }
  return data.message || `Request failed with status ${fallbackStatus}.`;
}

async function requestJson(path, options = {}) {
  const url = `${API_BASE_URL}${path}`;
  let response;
  try {
    response = await fetch(url, {
      ...options,
      headers: {
        Accept: "application/json",
        ...(options.body ? { "Content-Type": "application/json" } : {}),
        ...(options.headers || {}),
      },
    });
  } catch (err) {
    if (err.name === "AbortError") {
      throw err;
    }
    throw new ApiError(
      "Unable to reach the backend routing service. Verify the Django server is running and try again.",
      { status: 0, code: "network_error" }
    );
  }

  let data = null;
  try {
    data = await response.json();
  } catch {
    data = null;
  }

  if (!response.ok) {
    throw new ApiError(extractErrorMessage(data, response.status), {
      status: response.status,
      code: data?.error || "api_error",
      details: data?.details || null,
    });
  }

  return data;
}

export function checkHealth({ signal } = {}) {
  return requestJson("/api/health/", { method: "GET", signal });
}

export function geocodeLocations(query, { signal } = {}) {
  const encoded = encodeURIComponent(query.trim());
  return requestJson(`/api/geocode/?q=${encoded}`, { method: "GET", signal });
}

export function planRoutes(payload, { signal } = {}) {
  return requestJson("/api/plan/", {
    method: "POST",
    body: JSON.stringify(payload),
    signal,
  });
}

export function downsampleCoordinates(coordinates, maxPoints = 150) {
  if (!Array.isArray(coordinates) || coordinates.length <= maxPoints) {
    return coordinates || [];
  }
  const sampled = [];
  const step = (coordinates.length - 1) / (maxPoints - 1);
  for (let i = 0; i < maxPoints; i += 1) {
    const idx = Math.min(coordinates.length - 1, Math.round(i * step));
    sampled.push(coordinates[idx]);
  }
  return sampled;
}

export function fetchCorridorForecast(payload, { signal } = {}) {
  return requestJson("/api/forecast/corridor/", {
    method: "POST",
    body: JSON.stringify(payload),
    signal,
  });
}
