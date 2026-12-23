// Slice D's words read correctly for one of something (docs/spec/glossary.md: plain sentences).
import { describe, expect, test } from "vitest";
import { w } from "./words";

describe("counted sentences", () => {
  test("one entry with no date", () => {
    expect(w("timeline.undated_banner", { count: 1 })).toMatch(/^1 entry has no confirmed date yet, so it cannot/);
    expect(w("timeline.undated_banner", { count: 3 })).toMatch(/^3 entries have no confirmed date yet, so they cannot/);
  });
  test("one entry whose arrival is not known, in the pack's word for the practice", () => {
    expect(w("consultation.unknown_fold", { count: 1, practice: "clinic" })).toBe("We can't tell when 1 entry reached the clinic.");
    expect(w("consultation.unknown_fold", { count: 2, practice: "clinic" })).toBe("We can't tell when 2 entries reached the clinic.");
  });
  test("with no word from the pack it says only that they arrived", () => {
    expect(w("consultation.unknown_fold_plain", { count: 1 })).toBe("We can't tell when 1 entry arrived.");
    expect(w("consultation.unknown_fold_plain", { count: 2 })).toBe("We can't tell when 2 entries arrived.");
  });
});

describe("plain words", () => {
  test("an arrival we cannot tell, and a check that only prompts", () => {
    expect(w("consultation.arrival_unknown")).toBe("We can't tell when this arrived");
    expect(w("things.gentle")).toBe("· only a prompt");
  });
  test("a page guess with no pack word for the kind", () => {
    expect(w("availability.software_label")).toBe("We placed this by the kind of page it looked like. Please check the page.");
  });
});
