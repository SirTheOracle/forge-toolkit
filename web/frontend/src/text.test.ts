import { describe, expect, it } from "vitest";
import { formatWait, oneLine, relativeAge } from "./text";

describe("oneLine", () => {
  it("takes the first non-empty line and strips Markdown markers", () => {
    expect(oneLine("\n\n## **Fix** the `dedupe` key\nsecond line")).toBe("Fix the dedupe key");
    expect(oneLine("- [docs](https://x.test) are ready")).toBe("docs are ready");
    expect(oneLine("> quoted   text\twith  gaps")).toBe("quoted text with gaps");
  });

  it("keeps HTML as literal text", () => {
    expect(oneLine("<b>bold</b> result")).toBe("<b>bold</b> result");
  });

  it("returns an empty string for empty or blank input", () => {
    expect(oneLine(null)).toBe("");
    expect(oneLine(undefined)).toBe("");
    expect(oneLine(" \n \n")).toBe("");
  });

  it("clips long input at a word boundary with an ellipsis", () => {
    expect(oneLine("one two three four five", 12)).toBe("one two…");
    const long = oneLine("word ".repeat(100));
    expect(long.length).toBeLessThanOrEqual(160);
    expect(long.endsWith("…")).toBe(true);
  });
});

describe("formatWait and relativeAge", () => {
  const now = "2026-12-04T12:00:00Z";
  it("formats each boundary", () => {
    expect(formatWait("2026-12-04T11:59:31Z", now)).toBe("<1m");
    expect(formatWait("2026-12-04T11:56:00Z", now)).toBe("4m");
    expect(formatWait("2026-12-04T11:00:00Z", now)).toBe("1h");
    expect(formatWait("2026-12-04T10:55:00Z", now)).toBe("1h 5m");
    expect(formatWait("2026-12-03T11:00:00Z", now)).toBe("1d");
    expect(formatWait("2026-12-02T12:00:00Z", now)).toBe("2d");
    expect(formatWait("2026-12-04T12:05:00Z", now)).toBe("<1m");
  });

  it("returns null for missing or invalid dates", () => {
    expect(formatWait(null, now)).toBeNull();
    expect(formatWait("not a date", now)).toBeNull();
    expect(formatWait("2026-12-04T11:00:00Z", "t")).toBeNull();
    expect(relativeAge("bad", now)).toBeNull();
  });

  it("says just now or N ago", () => {
    expect(relativeAge("2026-12-04T11:59:50Z", now)).toBe("just now");
    expect(relativeAge("2026-12-04T11:29:00Z", now)).toBe("31m ago");
  });
});
