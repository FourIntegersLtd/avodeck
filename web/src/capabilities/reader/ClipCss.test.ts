// The clip bar's buttons and name box are as large as everywhere else on the reader (52px, 17px type).
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, test } from "vitest";

const css = readFileSync(join(__dirname, "reader.css"), "utf8");
const rule = (selector: string) => css.split("\n").find((line) => line.trim().startsWith(selector)) ?? "";

describe("the clip bar", () => {
  test("its buttons and name box are at least 52px tall", () => {
    expect(rule(".rd-clipbar .av-button")).toMatch(/min-height:\s*52px/);
    expect(rule(".rd-clipbar__name")).toMatch(/min-height:\s*52px/);
  });

  test("its text is at least 17px", () => {
    expect(rule(".rd-clipbar__name")).toMatch(/font-size:\s*17px/);
  });

  test("the box handles are big enough to catch with a finger", () => {
    expect(rule(".rd-clipbox__handle")).toMatch(/width:\s*(2[4-9]|[3-9]\d)px/);
  });
});
