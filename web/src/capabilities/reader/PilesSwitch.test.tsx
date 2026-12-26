// Screen 9c, changing group: what is on screen always belongs to the group that is open. Until that group's answer is
// here nothing of the last one is shown under its name, and an answer that comes late for the last one is left alone.
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";
import { http, server } from "../../test/api";
import { renderAt } from "../../test/render";
import { mockOrder, orderEntry } from "./readingOrderMock";
import { CASE_ID } from "./testData";
import "./index";

const PATH = `/cases/${CASE_ID}/read/reading-order?group=match`;
const row = (page: number) => screen.findByLabelText(`Entry on page ${page}`);
const tab = async (name: RegExp) => within(await screen.findByRole("navigation", { name: "Groups of entries" })).getByRole("link", { name });

/** Holds back the list requests that match, until released; they are then answered as ever. */
function hold(matches: (query: URLSearchParams) => boolean) {
  let release = () => {};
  const gate = new Promise<void>((resolve) => (release = resolve));
  const held = { release, answered: 0 };
  server.use(
    http.get(`/v1/cases/${CASE_ID}/entries`, async ({ request }) => {
      if (!matches(new URL(request.url).searchParams)) return;
      await gate;
      held.answered += 1;
    }),
  );
  return held;
}
const settle = () => new Promise((resolve) => setTimeout(resolve, 100));

test("after choosing another group, nothing of the last one is shown under its name while it loads", async () => {
  mockOrder([orderEntry(11, { read: true, locked: false }), orderEntry(12, { band: "possible" })]);
  const held = hold((q) => q.get("pile") === "possible");
  renderAt(PATH);
  await row(11);
  await userEvent.click(await tab(/^Read next/));
  expect(await tab(/^Read next/)).toHaveAttribute("aria-current", "page");
  expect(screen.queryByRole("heading", { level: 2, name: "Read next" })).toBeNull();
  expect(screen.queryByText("1 of 1 read")).toBeNull();
  expect(screen.queryByLabelText("Entry on page 11")).toBeNull();
  held.release();
  expect(await row(12)).toBeVisible();
  expect(screen.getByRole("heading", { level: 2, name: "Read next" })).toBeVisible();
  expect(screen.getByText("0 of 1 read")).toBeVisible();
});

test("more entries that arrive after another group was chosen are not added to it", async () => {
  mockOrder([...Array.from({ length: 501 }, (_, i) => orderEntry(i + 1)), orderEntry(900, { band: "possible" })]);
  const held = hold((q) => q.get("cursor") === "500");
  renderAt(PATH);
  await row(1);
  await userEvent.click(screen.getByRole("button", { name: "Show more" }));
  await userEvent.click(await tab(/^Read next/));
  await row(900);
  held.release();
  await settle();
  expect(held.answered).toBe(1);
  expect(screen.queryByLabelText("Entry on page 501")).toBeNull();
  expect(screen.getByText("0 of 1 read")).toBeVisible();
}, 20_000);
