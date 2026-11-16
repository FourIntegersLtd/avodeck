// Screen 9, Reading, with the focused-review work (decision 0039, flag `focus_filter`): the way into the groups, and
// the words that matched marked on the page. With the flag off the reader is as it was.
import { screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { forgetPages } from "../../foundation/lib/pageImageCache";
import { launchPack } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { CASE_ID } from "./testData";
import { mockReader } from "./testing";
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

describe("The way into the groups", () => {
  test("is a link on the reading screen when the flag is on", async () => {
    mockReader(launchPack, { flags: { focus_filter: true } });
    renderAt(`/cases/${CASE_ID}/read/118`);
    const link = await screen.findByRole("link", { name: "Read what matters first" });
    expect(link).toHaveAttribute("href", `/cases/${CASE_ID}/read/piles`);
  });

  test("is not there when the flag is off", async () => {
    mockReader(launchPack);
    renderAt(`/cases/${CASE_ID}/read/118`);
    await screen.findByRole("link", { name: "Read by transcript" });
    expect(screen.queryByRole("link", { name: "Read what matters first" })).toBeNull();
  });
});

describe("The words that matched, on the page", () => {
  const AT = `/cases/${CASE_ID}/read/118?match=p118w1a,p118w1b&term=anaemia`;

  test("are marked once the page is read, and the term is named", async () => {
    mockReader(launchPack, { alreadyRead: true, flags: { focus_filter: true } });
    renderAt(AT);
    expect(await screen.findByTestId("match-mark-0")).toBeInTheDocument();
    expect(screen.getByTestId("match-mark-1")).toBeInTheDocument();
    expect(screen.queryByTestId("match-mark-2")).toBeNull();
    expect(screen.getByText("Marked on this page: words that match \"anaemia\"")).toBeVisible();
  });

  test("are not marked before the page is read (its words are not shown yet)", async () => {
    const api = mockReader(launchPack, { flags: { focus_filter: true } });
    renderAt(AT);
    await screen.findByRole("link", { name: "Read what matters first" });
    await waitFor(() => expect(api.read).toBe(false));
    expect(screen.queryByTestId("match-mark-0")).toBeNull();
  });

  test("are not marked when the flag is off", async () => {
    mockReader(launchPack, { alreadyRead: true });
    renderAt(AT);
    await screen.findByRole("link", { name: "Read by transcript" });
    expect(screen.queryByTestId("match-mark-0")).toBeNull();
  });
});
