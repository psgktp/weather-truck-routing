function getTimeZoneOffsetMinutes(utcDate, timeZone) {
  const formatter = new Intl.DateTimeFormat("en-US", {
    timeZone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23",
  });
  const parts = formatter.formatToParts(utcDate);
  const map = {};
  for (const p of parts) {
    if (p.type !== "literal") map[p.type] = Number(p.value);
  }
  const asUtc = Date.UTC(
    map.year,
    map.month - 1,
    map.day,
    map.hour === 24 ? 0 : map.hour,
    map.minute,
    map.second
  );
  return Math.round((asUtc - utcDate.getTime()) / 60000);
}

function formatOffset(offsetMinutes) {
  if (offsetMinutes === 0) return "+00:00";
  const sign = offsetMinutes >= 0 ? "+" : "-";
  const abs = Math.abs(offsetMinutes);
  const hh = String(Math.floor(abs / 60)).padStart(2, "0");
  const mm = String(abs % 60).padStart(2, "0");
  return `${sign}${hh}:${mm}`;
}

/**
 * Convert wall-clock date (YYYY-MM-DD) and time (HH:MM) in an explicit IANA timezone
 * into an ISO-8601 string with explicit UTC offset (e.g. "2026-12-17T08:00:00-06:00").
 */
export function buildIsoWithTimezone(dateStr, timeStr, timeZone) {
  if (!dateStr || !timeStr || !timeZone) return null;
  const dateParts = dateStr.split("-").map(Number);
  const timeParts = timeStr.split(":").map(Number);
  if (dateParts.length !== 3 || timeParts.length < 2) return null;

  const [year, month, day] = dateParts;
  const [hour, minute] = timeParts;
  if ([year, month, day, hour, minute].some((n) => Number.isNaN(n))) return null;

  // Approximate UTC instant, then refine offset twice to handle DST transitions accurately
  const guessUtc = new Date(Date.UTC(year, month - 1, day, hour, minute, 0));
  if (Number.isNaN(guessUtc.getTime())) return null;

  try {
    if (guessUtc.getUTCFullYear() !== year || guessUtc.getUTCMonth() !== month - 1 ||
        guessUtc.getUTCDate() !== day || guessUtc.getUTCHours() !== hour ||
        guessUtc.getUTCMinutes() !== minute) return null;

    const offsets = [-24, 0, 24].map((hours) =>
      getTimeZoneOffsetMinutes(new Date(guessUtc.getTime() + hours * 3600000), timeZone)
    );
    // The larger offset gives the first occurrence in a fall-back overlap.
    const offsetMin = offsets.sort((a, b) => b - a).find((offset) => {
      const candidate = new Date(guessUtc.getTime() - offset * 60000);
      return getTimeZoneOffsetMinutes(candidate, timeZone) === offset;
    });
    if (offsetMin === undefined) return null;

    const yyyy = String(year).padStart(4, "0");
    const mm = String(month).padStart(2, "0");
    const dd = String(day).padStart(2, "0");
    const hh = String(hour).padStart(2, "0");
    const min = String(minute).padStart(2, "0");
    return `${yyyy}-${mm}-${dd}T${hh}:${min}:00${formatOffset(offsetMin)}`;
  } catch {
    return null;
  }
}

export function getDefaultDepartureFields(timeZone) {
  const future = new Date(Date.now() + 60 * 60 * 1000);
  // Round up to nearest 15 minutes
  const ms15 = 15 * 60 * 1000;
  const rounded = new Date(Math.ceil(future.getTime() / ms15) * ms15);

  try {
    const formatter = new Intl.DateTimeFormat("en-US", {
      timeZone,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    });
    const parts = formatter.formatToParts(rounded);
    const map = {};
    for (const p of parts) {
      if (p.type !== "literal") map[p.type] = p.value;
    }
    const hh = map.hour === "24" ? "00" : map.hour;
    return {
      date: `${map.year}-${map.month}-${map.day}`,
      time: `${hh}:${map.minute}`,
    };
  } catch {
    const iso = rounded.toISOString();
    return {
      date: iso.slice(0, 10),
      time: iso.slice(11, 16),
    };
  }
}

export function validateTripForm({
  origin,
  destination,
  departureDate,
  departureTime,
  departureTimeZone,
  loadWeightLbs,
  checkpointIntervalMiles,
}) {
  const errors = {};

  if (
    !origin ||
    typeof origin.latitude !== "number" ||
    typeof origin.longitude !== "number" ||
    !origin.formatted_address
  ) {
    errors.origin = "Select a valid origin location from the search suggestions.";
  }

  if (
    !destination ||
    typeof destination.latitude !== "number" ||
    typeof destination.longitude !== "number" ||
    !destination.formatted_address
  ) {
    errors.destination = "Select a valid destination location from the search suggestions.";
  }

  if (
    origin &&
    destination &&
    typeof origin.latitude === "number" &&
    typeof destination.latitude === "number" &&
    Math.abs(origin.latitude - destination.latitude) < 1e-5 &&
    Math.abs(origin.longitude - destination.longitude) < 1e-5
  ) {
    errors.destination = "Destination must be different from the origin.";
  }

  const isoTimestamp = buildIsoWithTimezone(
    departureDate,
    departureTime,
    departureTimeZone
  );
  if (!isoTimestamp) {
    errors.departure = "Enter a valid departure date and time in the selected timezone. Clocks may skip some times during daylight saving transitions.";
  } else {
    const parsedMs = Date.parse(isoTimestamp);
    if (Number.isNaN(parsedMs)) {
      errors.departure = "Departure timestamp could not be parsed.";
    } else if (parsedMs < Date.now() - 60000) {
      errors.departure = "Departure time cannot be in the past.";
    }
  }

  const numericWeight = Number(loadWeightLbs);
  if (
    loadWeightLbs === "" ||
    loadWeightLbs === null ||
    loadWeightLbs === undefined ||
    Number.isNaN(numericWeight)
  ) {
    errors.loadWeight = "Enter a valid numeric cargo weight in pounds (0 for empty truck).";
  } else if (numericWeight < 0 || numericWeight > 150000) {
    errors.loadWeight = "Cargo weight must be between 0 and 150,000 lbs.";
  }

  const intervalNum = Number(checkpointIntervalMiles);
  if (![10, 25, 50].includes(intervalNum)) {
    errors.checkpointInterval = "Select a checkpoint interval of 10, 25, or 50 miles.";
  }

  if (Object.keys(errors).length > 0) {
    return { valid: false, errors, payload: null, isoTimestamp };
  }

  return {
    valid: true,
    errors: {},
    isoTimestamp,
    payload: {
      origin: {
        name: origin.formatted_address,
        latitude: origin.latitude,
        longitude: origin.longitude,
      },
      destination: {
        name: destination.formatted_address,
        latitude: destination.latitude,
        longitude: destination.longitude,
      },
      departure_time: isoTimestamp,
      load_weight_lbs: numericWeight,
      checkpoint_interval_miles: intervalNum,
    },
  };
}
