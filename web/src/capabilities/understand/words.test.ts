// Slice D's words read correctly for one of something (docs/spec/glossary.md: plain sentences).
import { describe, expect, test } from "vitest";
import { w } from "./words";

describe("counted sentences", () => {
  test("one entry with no date", () => {
    expect(w("timeline.undated_banner", { count: 1 })).toMatch(/^1 entry has no confirmed date yet, so it cannot/);
    expect(w("timeline.undated_banner", { count: 3 })).toMatch(/^3 entries have no confirmed date yet, so they cannot/);
  });
  test("one entry whose arrival is not known", () => {
    expect(w("consultation.unknown_fold", { count: 1 })).toBe("1 entry — arrival not known for this visit");
    expect(w("consultation.unknown_fold", { count: 2 })).toBe("2 entries — arrival not known for this visit");
  });
});
