// Screen 9c's address uses the words on the screen ("reading order", "group"), as people see it and send it on. The
// address it had before still opens the same group and the same part of the check.
import { screen, waitFor } from "@testing-library/react";
import { expect, test } from "vitest";
import { screenPath } from "../../foundation/lib/screens";
import { renderAt } from "../../test/render";
import { mockOrder, orderEntry } from "./readingOrderMock";
import { CASE_ID } from "./testData";
import "./index";

const READ = `/cases/${CASE_ID}/read`;

test.each([
  ["piles", "reading-order"],
  ["piles?pile=possible", "reading-order?group=possible"],
  ["piles?pile=none&from=20", "reading-order?group=none&from=20"],
])("the old address %s opens %s", async (old, now) => {
  mockOrder([orderEntry(3)]);
  const { router } = renderAt(`${READ}/${old}`);
  expect(await screen.findByRole("heading", { level: 1, name: "Your reading order" })).toBeVisible();
  await waitFor(() => expect(router.state.location.pathname + router.state.location.search).toBe(`${READ}/${now}`));
  expect(router.state.historyAction).toBe("REPLACE"); // "Back" leaves the screen, it does not come round again
});

test("the groups and the check are linked to by the new address", async () => {
  mockOrder([orderEntry(3), orderEntry(5, { band: "none" })]);
  renderAt(`${READ}/reading-order?group=match`);
  expect(await screen.findByRole("link", { name: /^Read next/ })).toHaveAttribute("href", `${READ}/reading-order?group=possible`);
  expect(screen.getByRole("link", { name: /^Must read in full/ })).toHaveAttribute("href", `${READ}/reading-order?group=core`);
  expect(screen.getByRole("link", { name: "Check the entries with no link found" })).toHaveAttribute("href", `${READ}/reading-order?group=none`);
});

test("other screens are given the new address", () => {
  expect(screenPath("S09c", { caseId: CASE_ID })).toBe(`${READ}/reading-order`);
});
