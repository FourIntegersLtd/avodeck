// These two screens cannot take a citation out of a saved change or answer, so a refusal that may need it says who
// can help (ADR 0050 section 4).
import { describe, expect, test } from "vitest";
import { ApiError } from "../../foundation/platform-client";
import { signRefusal } from "./shared";

const HELP = "If you can't put this right yourself, please contact support. Nothing you have written is lost.";
const ERRORS = { citation_problems: "after_serving.error.citation_problems" };

const refused = (code: string, extra: Record<string, unknown> = {}) =>
  signRefusal(new ApiError(409, code, extra), ERRORS, "en-GB");

const open = (code: string) => refused("not_signable", { open: [{ code, count: 1, pages: [7] }] });

describe("a refused signing says who can help", () => {
  test("when a cited fact no longer stands", () => {
    expect(refused("citation_problems").at(-1)).toBe(HELP);
  });

  test.each(["failed_page_cited", "open_conflict"])("when the page is %s", (code) => {
    expect(open(code).at(-1)).toBe(HELP);
  });

  test.each(["processing_incomplete", "late_facts_unacknowledged"])("but not when the page is %s", (code) => {
    expect(open(code)).not.toContain(HELP);
  });
});
