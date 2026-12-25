// Screen 9c: the check of the entries with no link found is named on the reading order's first screen (audit row FR-07).
import { screen } from "@testing-library/react";
import { expect, test } from "vitest";
import { renderAt } from "../../test/render";
import { mockOrder, orderEntry } from "./readingOrderMock";
import { CASE_ID } from "./testData";
import "./index";

const PATH = `/cases/${CASE_ID}/read/reading-order`;

test("the reading order's first screen has a link to the check, and the link opens it", async () => {
  mockOrder([orderEntry(11, { core: true, core_reason: "period" }), orderEntry(15, { band: "none" })]);
  const { user } = renderAt(PATH);
  await user.click(await screen.findByRole("link", { name: "Check the entries with no link found" }));
  expect(await screen.findByRole("button", { name: "Show me some entries" })).toBeEnabled();
  expect(screen.queryByRole("link", { name: "Check the entries with no link found" })).toBeNull();
});

test("there is no link when no entry is in that group", async () => {
  mockOrder([orderEntry(11)]);
  renderAt(PATH);
  await screen.findByLabelText("Entry on page 11");
  expect(screen.queryByRole("link", { name: "Check the entries with no link found" })).toBeNull();
});
