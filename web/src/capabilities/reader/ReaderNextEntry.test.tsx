// Screen 9, an entry opened from the reading order: once it is read, the main button goes on in that order, not to the
// next page of the bundle (audit row FR-06). The keys do as the button does, and one opened from the check of the entries
// with no link found goes back to that check. Which entry is next is the server's to say (its own tests pin the order).
import { screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, test } from "vitest";
import type { Schemas } from "../../foundation/platform-client";
import { http, json, server } from "../../test/api";
import { renderAt } from "../../test/render";
import { entryId, mockOrder, orderEntry } from "./readingOrderMock";
import { CASE_ID } from "./testData";
import { stubPagePictures } from "./testing";
import "./index";

beforeEach(stubPagePictures);

const AT = `/cases/${CASE_ID}/read/118?entry=${entryId(118)}`;
const opened = (over: Partial<Schemas["PileEntry"]> = {}) => orderEntry(118, over);
const nextButton = async () => {
  const next = await screen.findByRole("button", { name: "Next entry" });
  await waitFor(() => expect(next).toBeEnabled());
  return next;
};

async function openAndRead(entries: Array<Schemas["PileEntry"]>) {
  const now = mockOrder(entries);
  const { user, router } = renderAt(AT);
  const button = await screen.findByRole("button", { name: /^I've read this/ });
  await waitFor(() => expect(button).toBeEnabled());
  expect([...now.asked, ...now.nextAsked]).toEqual([]); // nothing about the order is asked before the read (rule 3)
  await user.click(button);
  await nextButton();
  return { now, user, router };
}

describe("After reading an entry from the reading order", () => {
  test("the button opens the entry the server names next, not the next page", async () => {
    const { now, user, router } = await openAndRead([orderEntry(300), opened(), orderEntry(42)]);
    expect(screen.queryByRole("button", { name: "Next page" })).toBeNull();
    await user.click(await nextButton());
    await waitFor(() => expect(router.state.location.pathname).toBe(`/cases/${CASE_ID}/read/42`));
    expect(new URLSearchParams(router.state.location.search).get("entry")).toBe(entryId(42));
    expect(now.nextAsked).toEqual([entryId(118)]); // the server decides the order: only where we are is sent
    expect(now.asked.every((q) => q.has("entry_id"))).toBe(true); // no list is fetched to find it
  });

  test("when every entry is read it says so and stays", async () => {
    const { user, router } = await openAndRead([orderEntry(42, { read: true }), opened()]);
    await user.click(await nextButton());
    expect(await screen.findByText("You've read every entry in your reading order.")).toBeVisible();
    expect(router.state.location.pathname).toBe(`/cases/${CASE_ID}/read/118`);
  });

  test.each([
    ["scoring", "We're putting your records in reading order. You can read in page order meanwhile."],
    ["failed", "We couldn't sort your records this time. You can read them in page order."],
    ["idle", "Your records have not been sorted yet. You can read them in page order."],
  ] as const)("with the order %s it never says everything is read, and offers page order", async (status, words) => {
    const { now, user, router } = await openAndRead([opened(), orderEntry(42)]);
    now.status = status;
    await user.click(await nextButton());
    expect(await screen.findByText(words)).toBeVisible();
    expect(screen.queryByText(/You've read every entry/)).toBeNull();
    await user.click(screen.getByRole("link", { name: "Show all in page order" }));
    await waitFor(() => expect(router.state.location.search).toBe(""));
    expect(router.state.location.pathname).toMatch(/\/read\/\d+$/);
  });
});

describe("A page whose earlier read did not count", () => {
  test("says why, and can be read again before going on", async () => {
    const now = mockOrder([opened({ list: "to_read", sort_order: 1, read: true, read_again: true }), orderEntry(42)]);
    now.reader.read = true;
    const { user } = renderAt(AT);
    const button = await screen.findByRole("button", { name: /^I've read this/ });
    expect(screen.getByText(/Please read this page again/)).toBeVisible();
    await waitFor(() => expect(button).toBeEnabled());
    await user.click(button);
    await nextButton();
    expect(now.entries[0]?.read_again).toBeUndefined();
    expect(screen.queryByText(/Please read this page again/)).toBeNull();
    expect(screen.queryByRole("button", { name: /^I've read this/ })).toBeNull();
  });
});

describe("The keys on an entry opened from the reading order", () => {
  test.each(["{ArrowRight}", "j"])("%s does what the button does: the next entry", async (key) => {
    const { user, router } = await openAndRead([opened(), orderEntry(42)]);
    await user.keyboard(key);
    await waitFor(() => expect(router.state.location.pathname).toBe(`/cases/${CASE_ID}/read/42`));
    expect(new URLSearchParams(router.state.location.search).get("entry")).toBe(entryId(42));
  });

  test("the list of shortcuts says so", async () => {
    const { user } = await openAndRead([opened(), orderEntry(42)]);
    await user.keyboard("?");
    const hints = within(screen.getByRole("group", { name: "Keyboard shortcuts" }));
    expect(hints.getByText("next entry")).toBeVisible();
    expect(hints.getByText(/J next entry · K previous page/)).toBeVisible();
    expect(hints.queryByText(/change page/)).toBeNull();
  });

  test("before the read they pass the entry over, and say when it is the only one left", async () => {
    mockOrder([opened(), orderEntry(42, { read: true })]);
    const { user, router } = renderAt(AT);
    await screen.findByRole("button", { name: /^I've read this/ });
    await user.keyboard("{ArrowRight}");
    expect(await screen.findByText("This is the only entry you have not read yet.")).toBeVisible();
    expect(router.state.location.pathname).toBe(`/cases/${CASE_ID}/read/118`);
  });
});

describe("An entry opened from the check of those with no link found", () => {
  const spot = { drawn: true, answered: false, focus_version: 1, sample_size: 100, intended_size: 40, drawn_size: 40, answered_count: 0, waiting_words: [], next_cursor: null };
  async function openFromCheck() {
    const now = mockOrder([opened(), orderEntry(42)]);
    server.use(
      http.get(`/v1/cases/${CASE_ID}/focus/spot-check`, () =>
        json({ ...spot, entries: [{ id: entryId(118), kind: "note", event_date: null, first_page: 118, last_page: 118, answer: null, read: now.entries[0]!.read }] }),
      ),
    );
    const { user, router } = renderAt(`/cases/${CASE_ID}/read/reading-order?group=check&from=20`);
    await user.click(within(await screen.findByRole("region", { name: "Check the entries with no link found" })).getByRole("link", { name: "Read page 118" }));
    const button = await screen.findByRole("button", { name: /^I've read this/ });
    await waitFor(() => expect(button).toBeEnabled());
    await user.click(button);
    const back = await screen.findByRole("button", { name: "Back to the check" });
    await waitFor(() => expect(back).toBeEnabled());
    return { user, router, back };
  }
  const backThere = (router: { state: { location: { pathname: string; search: string } } }) =>
    waitFor(() => expect(router.state.location.pathname + router.state.location.search).toBe(`/cases/${CASE_ID}/read/reading-order?group=check&from=20`));

  test("goes back to the part of the check it came from, to be answered", async () => {
    const { user, router, back } = await openFromCheck();
    expect(screen.queryByRole("button", { name: "Next entry" })).toBeNull();
    await user.click(back);
    await backThere(router);
    expect(await screen.findByRole("button", { name: "This matters" })).toBeEnabled();
  });

  test("and so does the key, as the list of shortcuts says", async () => {
    const { user, router } = await openFromCheck();
    await user.keyboard("?");
    expect(within(screen.getByRole("group", { name: "Keyboard shortcuts" })).getByText("back to the check")).toBeVisible();
    await user.keyboard("{Escape}");
    await user.keyboard("{ArrowRight}");
    await backThere(router);
  });
});
