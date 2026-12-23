// The two looks a browser pass found wrong (N-023, N-050). jsdom lays nothing out, so the stylesheet is read.
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, test } from "vitest";

const css = readFileSync(resolve(process.cwd(), "src/capabilities/setup/setup.css"), "utf8");
/** Everything declared for exactly this selector. */
const rule = (selector: string) =>
  [...css.matchAll(/^([^{}\n]+)\{([^}]*)\}/gm)].filter((m) => m[1]!.trim() === selector).map((m) => m[2]).join(";");

test("the letter pane keeps the screen's own type and gives the page its width", () => {
  expect(rule(".av-setup-letter")).not.toMatch(/font-family|line-height/);
  expect(rule(".av-setup-letter")).toMatch(/padding: var\(--space-3\)/);
});

test("the letter viewer's toolbar stays put when the page is zoomed or scrolled", () => {
  expect(rule(".av-setup-letter .av-pageview__bar")).toMatch(/position: sticky/);
  expect(rule(".av-setup-letter > *")).toMatch(/min-width: 0/);
});

test("a saved answer on the profile is not drawn as an empty box", () => {
  expect(rule(".av-setup-box")).not.toMatch(/border|background/);
});
