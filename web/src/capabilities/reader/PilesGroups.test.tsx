// Screen 9c: how many entries there are, each counted once (audit row FR-12); a group is named by what was done, not by
// what is worth reading (FR-13); read and not read look different (FR-20).
import { screen, within } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "vitest";
import { renderAt } from "../../test/render";
import { mockOrder, orderEntry } from "./readingOrderMock";
import { CASE_ID } from "./testData";
import "./index";

const PATH = `/cases/${CASE_ID}/read/piles`;
const must = { core: true, core_reason: "period" } as const;

test("the screen says how many entries there are, and that one to read in full is in two places but counted once", async () => {
  mockOrder([orderEntry(11, must), orderEntry(12, { ...must, band: "none" }), orderEntry(13), orderEntry(14, { band: "none" }), orderEntry(15, { band: "unsorted" })]);
  renderAt(PATH);
  expect(
    await screen.findByText("5 entries in all. Every one is in one of the groups from \"Read first\" on. The 2 you must read in full are also listed on their own, so do not add them on again."),
  ).toBeVisible();
});

test("with nothing that must be read in full only the total is said", async () => {
  mockOrder([orderEntry(13), orderEntry(14, { band: "none" })]);
  renderAt(PATH);
  expect(await screen.findByText("2 entries in all.")).toBeVisible();
});

test("no group is named as worth reading: the pack's own list is named by what was done", async () => {
  mockOrder([orderEntry(13), orderEntry(14, { band: "always" })]);
  renderAt(PATH);
  const groups = within(await screen.findByRole("navigation", { name: "Groups of entries" }));
  expect(groups.getByRole("link", { name: /Listed whatever the searches found/ })).toHaveAttribute("href", `${PATH}?pile=always`);
  expect(screen.queryByText(/worth reading/i)).toBeNull();
});

test("an entry not read yet does not have the colour of one that is read", async () => {
  mockOrder([orderEntry(13), orderEntry(14, { read: true, locked: false })]);
  renderAt(PATH);
  const css = readFileSync(join(__dirname, "reader.css"), "utf8");
  const colour = (el: HTMLElement) =>
    [...el.classList].flatMap((c) => [...css.matchAll(new RegExp(`\\.${c} \\{[^}]*?[ ;]color: ([^;]+);`, "g"))].map((m) => m[1])).pop();
  const read = colour(await screen.findByText("You've read this"));
  const unread = colour(screen.getByText("Not read yet"));
  expect(read).toBe("var(--green)");
  expect(unread).toBe("var(--slate)");
});
