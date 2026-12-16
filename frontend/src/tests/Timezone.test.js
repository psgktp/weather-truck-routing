import { describe, expect, it } from "vitest";
import { buildIsoWithTimezone } from "../utils/validation";

describe("departure wall-clock time", () => {
  it("rejects an hour skipped during spring forward", () => {
    expect(buildIsoWithTimezone("2027-03-14", "02:30", "America/Chicago")).toBeNull();
    expect(buildIsoWithTimezone("2027-03-14", "03:30", "America/Chicago"))
      .toBe("2027-03-14T03:30:00-05:00");
  });

  it("uses the first occurrence of a repeated fall-back time", () => {
    expect(buildIsoWithTimezone("2027-11-07", "01:30", "America/Chicago"))
      .toBe("2027-11-07T01:30:00-05:00");
    expect(buildIsoWithTimezone("2027-11-07", "02:30", "America/Chicago"))
      .toBe("2027-11-07T02:30:00-06:00");
  });
});
