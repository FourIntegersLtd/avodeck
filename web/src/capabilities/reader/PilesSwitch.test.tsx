// Screen 9c, changing group: what is on screen always belongs to the group that is open. Until that group's answer is
// here nothing of the last one is shown under its name, and an answer that comes late for the last one is left alone.
// Changing the window's width moves how the searches went, and neither asks for it again nor resets it.
import { act, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, test, vi } from "vitest";
import { apiError, http, json, server } from "../../test/api";
import { renderAt } from "../../test/render";
import { mockOrder, orderEntry } from "./readingOrderMock";
import { CASE_ID } from "./testData";
import "./index";

const PATH = `/cases/${CASE_ID}/read/reading-order?group=to_read`;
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
  mockOrder([orderEntry(11, { list: "to_read", sort_order: 1, read: true }), orderEntry(12)]);
  const held = hold((q) => q.get("list") === "other");
  renderAt(PATH);
  await row(11);
  await userEvent.click(await tab(/^Other pages/));
  expect(await tab(/^Other pages/)).toHaveAttribute("aria-current", "page");
  expect(screen.queryByRole("heading", { level: 2, name: "Other pages" })).toBeNull();
  expect(screen.queryByText("1 entry in this group")).toBeNull();
  expect(screen.queryByLabelText("Entry on page 11")).toBeNull();
  held.release();
  expect(await row(12)).toBeVisible();
  expect(screen.getByRole("heading", { level: 2, name: "Other pages" })).toBeVisible();
  expect(screen.getByText("0 of 1 read")).toBeVisible();
});

test("more entries that arrive after another group was chosen are not added to it", async () => {
  mockOrder([...Array.from({ length: 501 }, (_, i) => orderEntry(i + 1, { list: "to_read", sort_order: 1 })), orderEntry(900)]);
  const held = hold((q) => q.get("cursor") === "500");
  renderAt(PATH);
  await row(1);
  await userEvent.click(screen.getByRole("button", { name: "Show more" }));
  await userEvent.click(await tab(/^Other pages/));
  await row(900);
  held.release();
  await settle();
  expect(held.answered).toBe(1);
  expect(screen.queryByLabelText("Entry on page 501")).toBeNull();
  expect(screen.getByText("0 of 1 read")).toBeVisible();
}, 20_000);

test("going to another group and straight back shows the first group's own entries and count", async () => {
  mockOrder([orderEntry(11, { list: "to_read", sort_order: 1, read: true }), orderEntry(12)]);
  const held = hold((q) => q.get("list") === "other");
  renderAt(PATH);
  await row(11);
  await userEvent.click(await tab(/^Other pages/));
  await userEvent.click(await tab(/^To read/));
  held.release();
  await settle();
  expect(await row(11)).toBeVisible();
  expect(screen.getByRole("heading", { level: 2, name: "To read" })).toBeVisible();
  expect(screen.getByText("1 entry in this group")).toBeVisible();
  expect(screen.queryByLabelText("Entry on page 12")).toBeNull();
});

test("a group that cannot be loaded says so with a way to try again, not the last group's entries", async () => {
  mockOrder([orderEntry(11, { list: "to_read", sort_order: 1 }), orderEntry(12)]);
  let broken = true;
  server.use(
    http.get(`/v1/cases/${CASE_ID}/entries`, ({ request }) => {
      if (broken && new URL(request.url).searchParams.get("list") === "other") return apiError(400, "invalid");
    }),
  );
  renderAt(PATH);
  await row(11);
  await userEvent.click(await tab(/^Other pages/));
  const again = await screen.findByRole("button", { name: "Try again" });
  expect(screen.queryByLabelText("Entry on page 11")).toBeNull();
  broken = false;
  await userEvent.click(again);
  expect(await row(12)).toBeVisible();
});

test("a failure to show more that arrives after another group was chosen is not said there", async () => {
  mockOrder([...Array.from({ length: 501 }, (_, i) => orderEntry(i + 1, { list: "to_read", sort_order: 1 })), orderEntry(900)]);
  let release = () => {};
  const gate = new Promise<void>((resolve) => (release = resolve));
  let answered = 0;
  server.use(
    http.get(`/v1/cases/${CASE_ID}/entries`, async ({ request }) => {
      if (new URL(request.url).searchParams.get("cursor") !== "500") return;
      await gate;
      answered += 1;
      return apiError(400, "invalid");
    }),
  );
  renderAt(PATH);
  await row(1);
  await userEvent.click(screen.getByRole("button", { name: "Show more" }));
  await userEvent.click(await tab(/^Other pages/));
  await row(900);
  release();
  await settle();
  expect(answered).toBe(1);
  expect(screen.queryByRole("alert")).toBeNull();
  expect(document.querySelector(".av-notice--error")).toBeNull();
}, 20_000);

describe("Crossing the width where the groups have a column of their own", () => {
  afterEach(() => vi.unstubAllGlobals());
  let wide = true;
  const listeners = new Set<() => void>();
  function windowSize() {
    wide = true;
    vi.stubGlobal("matchMedia", (query: string) => ({
      get matches() {
        return wide && query === "(min-width: 960px)";
      },
      media: query,
      addEventListener: (_: string, changed: () => void) => listeners.add(changed),
      removeEventListener: (_: string, changed: () => void) => listeners.delete(changed),
    }));
  }
  const resize = (to: boolean) =>
    act(() => {
      wide = to;
      listeners.forEach((changed) => changed());
    });
  function searches(status: string) {
    const asked = { count: 0 };
    server.use(
      http.get(`/v1/cases/${CASE_ID}/focus/searches`, () => {
        asked.count += 1;
        return json({ focus_version: 1, searches: ["words", "codes", "meaning", "rules", "ai_read"].map((route) => ({ route, status, considered: 1, raised: 0, not_covered: 0 })) });
      }),
    );
    return asked;
  }
  const heading = () => screen.getByRole("heading", { name: "How the searches went" });
  const disclosure = () => heading().closest("details")!;

  test.each([
    ["opened", "ran", true],
    ["closed", "failed", false],
  ])("how the searches went stays %s as it was left, with focus, and is not asked for again", async (_, status, open) => {
    windowSize();
    mockOrder([orderEntry(11)]);
    const asked = searches(status);
    renderAt(PATH);
    await screen.findByRole("heading", { name: "How the searches went" });
    const summary = () => disclosure().querySelector("summary")!;
    summary().focus();
    await userEvent.click(summary());
    await act(settle);
    expect(disclosure().open).toBe(open);
    for (const to of [false, true]) {
      resize(to);
      expect(disclosure().open).toBe(open); // drawn at once, not after another answer
      expect(summary()).toHaveFocus();
    }
    expect(asked.count).toBe(1);
  });
});
