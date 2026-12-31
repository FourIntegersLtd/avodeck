// Screen 9c: how many entries there are, each counted once (audit row FR-12); a group is named by what was done, not by
// what is worth reading (FR-13); read and not read look different (FR-20).
import { screen, within } from "@testing-library/react";
import { expect, test } from "vitest";
import { renderAt } from "../../test/render";
import { mockOrder, orderEntry } from "./readingOrderMock";
import { CASE_ID } from "./testData";
import "./index";

const PATH = `/cases/${CASE_ID}/read/reading-order`;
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
  expect(groups.getByRole("link", { name: /Listed whatever the searches found/ })).toHaveAttribute("href", `${PATH}?group=always`);
  expect(screen.queryByText(/worth reading/i)).toBeNull();
});

test("an entry not read yet is marked apart from one that is read (its colour is checked in a real browser)", async () => {
  mockOrder([orderEntry(13), orderEntry(14, { read: true, locked: false })]);
  renderAt(PATH);
  expect(await screen.findByText("Not read yet")).toHaveClass("rd-pile-entry__read--not");
  expect(screen.getByText("You've read this")).not.toHaveClass("rd-pile-entry__read--not");
});
