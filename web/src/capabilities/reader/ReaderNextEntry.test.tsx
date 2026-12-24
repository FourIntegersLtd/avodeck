// Screen 9, an entry opened from the reading order: once it is read, the main button goes on in that order, not to the
// next page of the bundle (audit row FR-06).
import { screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { forgetPages } from "../../foundation/lib/pageImageCache";
import type { Schemas } from "../../foundation/platform-client";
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

async function readAndGoOn(entries: Array<Schemas["PileEntry"]>, part?: number) {
  const now = mockOrder(entries, { part });
  const { user, router } = renderAt(`/cases/${CASE_ID}/read/118?entry=${entryId(118)}`);
  const button = await screen.findByRole("button", { name: /^I've read this/ });
  await waitFor(() => expect(button).toBeEnabled());
  expect(now.asked).toEqual([]); // nothing about the order is asked before the read (rule 3)
  await user.click(button);
  const next = await screen.findByRole("button", { name: "Next entry" });
  await waitFor(() => expect(next).toBeEnabled());
  expect(screen.queryByRole("button", { name: "Next page" })).toBeNull();
  await user.click(next);
  await waitFor(() => expect(router.state.location.pathname).not.toBe(`/cases/${CASE_ID}/read/118`));
  return router.state.location;
}

describe("After reading an entry from the reading order", () => {
  test("the next entry in the group opens, not the next page", async () => {
    const at = await readAndGoOn([orderEntry(300), orderEntry(118), orderEntry(42)]);
    expect(at.pathname).toBe(`/cases/${CASE_ID}/read/42`);
    expect(new URLSearchParams(at.search).get("entry")).toBe(entryId(42));
  });

  test("an entry already read is passed over, and so is another entry on the same page", async () => {
    const at = await readAndGoOn([orderEntry(118), orderEntry(118, { id: entryId(9118) }), orderEntry(42, { read: true }), orderEntry(7)]);
    expect(at.pathname).toBe(`/cases/${CASE_ID}/read/7`);
  });

  test("those a search raised come before the rest of the group, as on the list", async () => {
    const at = await readAndGoOn([orderEntry(5), orderEntry(118, { routes: ["codes"] }), orderEntry(42, { routes: ["words"] })]);
    expect(at.pathname).toBe(`/cases/${CASE_ID}/read/42`);
  });

  test("the entries that must be read in full go on among themselves, then to the first group", async () => {
    const must = { core: true, core_reason: "period" } as const;
    expect((await readAndGoOn([orderEntry(118, { ...must, band: "none" }), orderEntry(8), orderEntry(200, must)])).pathname).toBe(`/cases/${CASE_ID}/read/200`);
  });

  test("after the last that must be read in full comes the first group", async () => {
    const must = { core: true, core_reason: "period" } as const;
    expect((await readAndGoOn([orderEntry(118, { ...must, band: "none" }), orderEntry(9, { band: "possible" }), orderEntry(8)])).pathname).toBe(`/cases/${CASE_ID}/read/8`);
  });

  test("a group sent in several parts is followed to its next part", async () => {
    expect((await readAndGoOn([orderEntry(118), orderEntry(42)], 1)).pathname).toBe(`/cases/${CASE_ID}/read/42`);
  });
});
