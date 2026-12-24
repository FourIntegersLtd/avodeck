// The Read step's first screen when focused review is on for the case: the reading order, with one button that opens its
// first entry; page order stays one tap away (audit row FR-15). With it off, reading starts page by page as before.
import { screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { forgetPages } from "../../foundation/lib/pageImageCache";
import { apiError, http, server } from "../../test/api";
import { renderAt } from "../../test/render";
import { entryId, mockOrder, orderEntry } from "./readingOrderMock";
import { CASE_ID } from "./testData";
import "./index";

class FakeObserver {
  observe() {}
  disconnect() {}
  unobserve() {}
  takeRecords() {
    return [];
  }
}
beforeEach(() => {
  forgetPages();
  vi.stubGlobal("IntersectionObserver", FakeObserver);
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:page"), revokeObjectURL: vi.fn() }));
  Element.prototype.scrollIntoView = vi.fn();
});

const READ = `/cases/${CASE_ID}/read`;
const must = { core: true, core_reason: "period" } as const;

describe("Opening the Read step", () => {
  test("shows the reading order, and 'Start reading' opens its first unread entry", async () => {
    mockOrder([orderEntry(3), orderEntry(129, { ...must, read: true, locked: false }), orderEntry(140, must)]);
    const { user, router } = renderAt(READ);
    expect(await screen.findByRole("heading", { level: 1, name: "Your reading order" })).toBeVisible();
    await user.click(await screen.findByRole("button", { name: "Start reading" }));
    await waitFor(() => expect(router.state.location.pathname).toBe(`${READ}/140`));
    expect(new URLSearchParams(router.state.location.search).get("entry")).toBe(entryId(140));
  });

  test("when every entry is read, the button says so and stays", async () => {
    mockOrder([orderEntry(3, { read: true, locked: false })]);
    const { user } = renderAt(READ);
    await user.click(await screen.findByRole("button", { name: "Start reading" }));
    expect(await screen.findByText("You've read every entry in your reading order.")).toBeVisible();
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
