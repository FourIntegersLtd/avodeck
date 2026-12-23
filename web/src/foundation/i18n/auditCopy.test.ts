// @vitest-environment node
// The 22 Dec 2026 audit's copy rows (U-section 10): the old words are gone and the new ones are in.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "vitest";
import { WEB } from "../guards/walk";

const read = (rel: string) => readFileSync(join(WEB, "src", rel), "utf8");
const FILES = [
  "foundation/i18n/en-GB.json",
  ...["setup", "write", "close", "trial", "organisations", "after-serving"].map((s) => `capabilities/${s}/words.ts`),
];
const ALL = FILES.map(read).join("\n");

test.each([
  "Judges notice experts",
  "balance over the last",
  "It keeps the records safe",
  "Nothing has been lost",
  "keep-until",
  "Readiness sheet",
  "no copy for the witness box",
  "Three things to decide",
  "beats our usual",
])("%s is no longer on screen", (old) => {
  expect(ALL).not.toContain(old);
});

test.each([
  "Courts may ask how often you act for each side.",
  "Who you acted for in the last {{months}} months",
  "Always on, to protect the records.",
  "Their {{identifier}}",
  "the date we delete them",
  "One page per question",
  "Nothing is saved on this computer yet. Make a copy from your trial pack while you are online.",
  "Three steps to close the case.",
  '"today.needs_you.title": "{{case}}: {{words}}"',
])("%s is what we say", (words) => {
  expect(ALL).toContain(words);
});
