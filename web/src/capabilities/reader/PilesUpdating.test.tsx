// Screen 9c while the same focus is sorted again (after a decision on a copy or on a page set aside): the order that
// was there stays, with a note that it is being updated. The wait and its times are only for a first sort.
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";
import { http, json, server } from "../../test/api";
import { renderAt } from "../../test/render";
import { mockOrder, orderEntry } from "./readingOrderMock";
import { CASE_ID } from "./testData";
import "./index";

const NOTE = 'This order is being updated. You can keep reading. The list under "Must read in full" may change when the update finishes.';
const WAIT = /We're putting your records in reading order/;
const at = (group: string) => renderAt(`/cases/${CASE_ID}/read/reading-order?group=${group}`);
const entry = (page: number) => screen.findByRole("article", { name: `Entry on page ${page}` });

test("the order stays and is said to be being updated", async () => {
  mockOrder([orderEntry(3), orderEntry(5, { band: "none" })], { updating: true });
  const { router } = at("match");
  expect(await screen.findByText(NOTE)).toBeVisible();
  expect(await entry(3)).toBeVisible();
  expect(screen.getByRole("link", { name: /^Read next/ })).toBeVisible();
  expect(screen.queryByText(WAIT)).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Open the first unread entry" }));
  await waitFor(() => expect(router.state.location.pathname).toBe(`/cases/${CASE_ID}/read/3`));
});

test("with everything on the must-read list read, it is still said that the list may change", async () => {
  mockOrder([orderEntry(3, { core: true, core_reason: "kind", read: true, locked: false }), orderEntry(4)], { updating: true });
  at("core");
  expect((await screen.findByRole("heading", { level: 2, name: "Must read in full" })).parentElement).toHaveTextContent("1 of 1 read");
  expect(screen.getByText(NOTE)).toBeVisible();
});

test("the entries not sorted yet are listed with it", async () => {
  mockOrder([orderEntry(3), orderEntry(8, { band: "unsorted" })], { status: "partial", updating: true });
  at("unsorted");
  expect(await entry(8)).toBeVisible();
  expect(screen.getByText(NOTE)).toBeVisible();
  expect(screen.getByText(/Some entries have not been sorted yet/)).toBeVisible();
});

test.each(["ready", "partial"] as const)("an order that is %s and not being updated has no such note", async (status) => {
  mockOrder([orderEntry(3)], { status });
  at("match");
  expect(await entry(3)).toBeVisible();
  expect(screen.queryByText(NOTE)).not.toBeInTheDocument();
});

test("a first sort keeps the wait and has no such note", async () => {
  mockOrder([], { status: "scoring" });
  at("match");
  expect(await screen.findByText(WAIT)).toBeVisible();
  expect(screen.queryByText(NOTE)).not.toBeInTheDocument();
});

test("the check waits until the order has been updated, and says so", async () => {
  mockOrder([orderEntry(5, { band: "none" })], { updating: true });
  server.use(http.post(`/v1/cases/${CASE_ID}/focus/spot-check`, () => json({ error: { code: "not_ready", message: "x" } }, 409)));
  at("none");
  await userEvent.click(await screen.findByRole("button", { name: "Show me some entries" }));
  expect(await screen.findByText(/You can do this check when that has finished/)).toBeVisible();
  expect(screen.getByText(NOTE)).toBeVisible();
});
