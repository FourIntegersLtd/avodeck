// Screen 9c: the group with no link found, and the check of it, before anything was drawn, with the answer the server
// really gives then (audit rows FR-01 and FR-07).
import { screen } from "@testing-library/react";
import { expect, test } from "vitest";
import { renderAt } from "../../test/render";
import { mockOrder, orderEntry } from "./readingOrderMock";
import { CASE_ID } from "./testData";
import "./index";

const PATH = `/cases/${CASE_ID}/read/reading-order`;

test("the group with no link found opens before any check was drawn: its entries and the way to start the check", async () => {
  mockOrder([orderEntry(15, { band: "none" })]);
  renderAt(`${PATH}?group=none`);
  expect(await screen.findByRole("heading", { name: "Check the entries with no link found" })).toBeVisible();
  expect(await screen.findByRole("button", { name: "Show me some entries" })).toBeEnabled();
  expect(await screen.findByLabelText("Entry on page 15")).toBeVisible();
  expect(screen.queryByRole("heading", { name: "Words you found" })).toBeNull();
});
