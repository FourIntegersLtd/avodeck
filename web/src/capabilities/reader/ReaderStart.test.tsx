// The Read step's first screen when focused review is on for the case: the reading order, with one button that opens its
// first entry; page order stays one tap away (audit row FR-15). With it off, reading starts page by page as before.
import { screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test } from "vitest";
import { apiError, http, server } from "../../test/api";
import { launchPack } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { entryId, mockOrder, orderEntry } from "./readingOrderMock";
import { CASE_ID } from "./testData";
import { mockReader, stubPagePictures } from "./testing";
import "./index";

beforeEach(stubPagePictures);

const READ = `/cases/${CASE_ID}/read`;
const must = { core: true, core_reason: "period" } as const;

describe("Opening the Read step", () => {
  test("shows the reading order, and its button opens the first unread entry, under a name of its own", async () => {
    mockOrder([orderEntry(129, { ...must, read: true, locked: false }), orderEntry(140, must), orderEntry(3)]);
    const { user, router } = renderAt(READ);
    expect(await screen.findByRole("heading", { level: 1, name: "Your reading order" })).toBeVisible();
    await user.click(await screen.findByRole("button", { name: "Open the first unread entry" }));
    await waitFor(() => expect(router.state.location.pathname).toBe(`${READ}/140`));
    expect(new URLSearchParams(router.state.location.search).get("entry")).toBe(entryId(140));
  });

  test("when every entry is read, the button says so and stays", async () => {
    mockOrder([orderEntry(3, { read: true, locked: false })]);
    const { user } = renderAt(READ);
    await user.click(await screen.findByRole("button", { name: "Open the first unread entry" }));
    expect(await screen.findByText("You've read every entry in your reading order.")).toBeVisible();
  });

  test("when the sort began again since the list was shown, it says that, not that everything is read", async () => {
    const now = mockOrder([orderEntry(3), orderEntry(140)]);
    const { user } = renderAt(READ);
    const start = await screen.findByRole("button", { name: "Open the first unread entry" });
    now.status = "scoring";
    await user.click(start);
    expect(await screen.findByText("We're putting your records in reading order. You can read in page order meanwhile.")).toBeVisible();
    expect(screen.queryByText(/You've read every entry/)).toBeNull();
    expect(screen.getByRole("link", { name: "Show all in page order" })).toBeVisible();
  });

  test("when the reading order cannot be loaded, the screen keeps its name and the way to page order", async () => {
    mockOrder([orderEntry(140)]);
    server.use(http.get(`/v1/cases/${CASE_ID}/entries`, () => apiError(500, "server_error")));
    const { user, router } = renderAt(READ);
    expect(await screen.findByRole("button", { name: "Try again" })).toBeVisible();
    expect(screen.getByRole("heading", { level: 1, name: "Your reading order" })).toBeVisible();
    await user.click(screen.getByRole("link", { name: "Show all in page order" }));
    await waitFor(() => expect(router.state.location.pathname).toMatch(/\/read\/\d+$/));
  });

  test("page order is still one tap away from there", async () => {
    mockOrder([orderEntry(140)]);
    const { user, router } = renderAt(READ);
    await user.click(await screen.findByRole("link", { name: "Show all in page order" }));
    await waitFor(() => expect(router.state.location.pathname).toMatch(/\/read\/\d+$/));
    expect(router.state.location.search).toBe("");
  });

  test("with the case's choice off, or not known, it opens a page as before", async () => {
    mockOrder([orderEntry(140)], { choice: { on: false } });
    const off = renderAt(READ);
    await waitFor(() => expect(off.router.state.location.pathname).toMatch(/\/read\/\d+$/));
    off.unmount();
    mockOrder([orderEntry(140)]);
    server.use(http.get(`/v1/cases/${CASE_ID}/focus-choice`, () => apiError(500, "server_error")));
    const unknown = renderAt(READ);
    await waitFor(() => expect(unknown.router.state.location.pathname).toMatch(/\/read\/\d+$/));
  });
});

// ROUGH-017: where reading starts, an expert who could focus on the issues is told so.
describe("The mention of focusing on the issues", () => {
  const MENTION = "You don't have to start with page 1. You can focus on the issues in this case, and the records that matter to them come first. Nothing is hidden.";
  const NONE_READ = { read: 0, total: 10, seconds_left: 900 };

  test("shows before the first page is read, with the way to the switch", async () => {
    mockReader(launchPack, { page: 1, progress: NONE_READ, focusChoice: { available: true, case_choice: false, on: false } });
    renderAt(`${READ}/1`);
    expect(await screen.findByText(MENTION)).toBeVisible();
    expect(screen.getByRole("link", { name: "See what you've been asked" })).toHaveAttribute("href", `/cases/${CASE_ID}/questions`);
  });

  test.each([
    ["it is not available", NONE_READ, { available: false, on: false }],
    ["it is on already", NONE_READ, { available: true, on: true }],
    ["reading has started", { read: 3, total: 10, seconds_left: 300 }, { available: true, case_choice: false, on: false }],
  ])("is not there when %s", async (_why, progress, focusChoice) => {
    mockReader(launchPack, { page: 1, progress, focusChoice });
    renderAt(`${READ}/1`);
    await screen.findByRole("button", { name: "I've read this page" });
    await screen.findByRole("progressbar");
    expect(screen.queryByText(MENTION)).toBeNull();
  });
});
