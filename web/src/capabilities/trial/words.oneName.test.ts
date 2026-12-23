// One name for the experts' discussion: the pack names it (its {{meeting}} and {{document}} words), so no
// trial string calls it a "meeting" alongside that name.
import { expect, test } from "vitest";
import { TRIAL_MESSAGES } from "./words";

test("no trial string names the discussion a meeting; the pack's words do", () => {
  const second = Object.entries(TRIAL_MESSAGES).filter(([, text]) => /\bmeetings?\b/i.test(text.replace(/\{\{\w+\}\}/g, "")));
  expect(second).toEqual([]);
});
