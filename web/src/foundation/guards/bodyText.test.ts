// Body text is at least 17px (AGENTS.md, accessibility). Captions, chips, table headings and page codes may be smaller; each one is named here.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "vitest";

const SHEETS = ["after-serving/after-serving.css", "reader/reader.css", "trial/trial.css"].map((path) => readFileSync(join(__dirname, "../../capabilities", path), "utf8"));
const CAPTIONS = [
  ".av-after-pillchip", ".av-after-claims th", ".av-after-state", ".av-after-dates th",
  ".rd-state", ".rd-label--small", ".rd-entry__page", ".rd-entry__date",
  ".av-trial-chip__rule", ".av-trial-grid thead th", ".av-trial-table th", ".av-trial-sheet__pages",
  ".av-trial-lookup__chip", ".av-trial-hit__chip", ".av-trial-hit__source",
];

test("no body text in after-serving, reader or trial is under 17px", () => {
  const small = SHEETS
    .flatMap((css) => [...css.matchAll(/([^{}]+)\{[^{}]*?font-size:\s*(\d+(?:\.\d+)?)px/g)])
    .filter(([, , px]) => Number(px) < 17)
    .map(([, selector]) => selector!.replace(/\/\*[\s\S]*?\*\//g, "").trim())
    .filter((selector) => !CAPTIONS.includes(selector));
  expect(SHEETS.length).toBeGreaterThan(0);
  expect(small).toEqual([]);
});
