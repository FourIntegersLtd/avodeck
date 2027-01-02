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
    const link = await screen.findByRole("link", { name: "Your reading order" });
    expect(link).toHaveAttribute("href", `/cases/${CASE_ID}/read/reading-order`);
  });

  test("is not there when the flag is off", async () => {
    mockReader(launchPack);
    renderAt(`/cases/${CASE_ID}/read/118`);
    await screen.findByRole("link", { name: "Read by transcript" });
    expect(screen.queryByRole("link", { name: "Your reading order" })).toBeNull();
  });
});

const TERM = "11111111-1111-4111-8111-111111111111";
const ENTRY = "00000000-0000-4000-8000-000000000001";
const OPENED = [{ id: ENTRY, first_page: 118, read: true, matched: [{ term_id: TERM, term: "anaemia", page_no: 118, word_ids: ["p118w1a", "p118w1b"] }] }];

describe("Focused review is the expert's choice for the case, beneath the flag", () => {
  const OFF = { available: true, case_choice: false, on: false };

  test("flag on but the case's choice off: no way into the groups, and no match marks", async () => {
    const api = mockReader(launchPack, { alreadyRead: true, flags: { focus_filter: true }, focusChoice: OFF, entries: OPENED });
    renderAt(`/cases/${CASE_ID}/read/118?match=p118w1a,p118w1b&term_id=${TERM}`);
    await screen.findByRole("link", { name: "Read by transcript" });
    expect(screen.queryByRole("link", { name: "Your reading order" })).toBeNull();
    expect(screen.queryByTestId("match-mark-0")).toBeNull();
    expect(api.entryLists).toEqual([]);
  });

  test("flag on but the case's choice off: an entry in the address is not read as an entry", async () => {
    const api = mockReader(launchPack, { flags: { focus_filter: true }, focusChoice: OFF });
    const { user } = renderAt(`/cases/${CASE_ID}/read/118?entry=${ENTRY}`);
    await user.click(await screen.findByRole("button", { name: "I've read this page" }));
    await waitFor(() => expect(api.reads).toHaveLength(1));
    expect(api.entryReads).toEqual([]);
  });

  test("flag off but the case's choice on: still the reader as before", async () => {
    mockReader(launchPack, { focusChoice: { available: false, case_choice: true, on: false } });
    renderAt(`/cases/${CASE_ID}/read/118`);
    await screen.findByRole("link", { name: "Read by transcript" });
    expect(screen.queryByRole("link", { name: "Your reading order" })).toBeNull();
  });
});

describe("The words that matched, on the page", () => {
  const AT = `/cases/${CASE_ID}/read/118?match=p118w1a,p118w1b&term_id=${TERM}`;
  const OPENED_AT = `/cases/${CASE_ID}/read/118?entry=${ENTRY}&match=p118w1a,p118w1b&term_id=${TERM}`;

  test("are marked once the page is read, and the term is named from the expert's own list", async () => {
    mockReader(launchPack, { alreadyRead: true, flags: { focus_filter: true }, entries: OPENED });
    renderAt(OPENED_AT);
    expect(await screen.findByTestId("match-mark-0")).toBeInTheDocument();
    expect(screen.getByTestId("match-mark-1")).toBeInTheDocument();
    expect(screen.queryByTestId("match-mark-2")).toBeNull();
    expect(await screen.findByText("Marked on this page: words that match \"anaemia\"")).toBeVisible();
  });

  test("a word put in the address is never shown or used: only term ids are looked up", async () => {
    mockReader(launchPack, { alreadyRead: true, flags: { focus_filter: true }, entries: OPENED });
    renderAt(`/cases/${CASE_ID}/read/118?match=p118w1a&term=planted`);
    expect(await screen.findByTestId("match-mark-0")).toBeInTheDocument();
    expect(screen.queryByText(/planted/)).toBeNull();
    expect(screen.getByText("Marked on this page: the words that matched")).toBeVisible();
  });

  test("an unknown term id names nothing and still marks the words", async () => {
    mockReader(launchPack, { alreadyRead: true, flags: { focus_filter: true }, entries: OPENED });
    renderAt(`/cases/${CASE_ID}/read/118?match=p118w1a&term_id=22222222-2222-4222-8222-222222222222`);
    expect(await screen.findByTestId("match-mark-0")).toBeInTheDocument();
    expect(screen.getByText("Marked on this page: the words that matched")).toBeVisible();
  });

  test("are not marked before the page is read (its words are not shown yet)", async () => {
    const api = mockReader(launchPack, { flags: { focus_filter: true } });
    renderAt(AT);
    await screen.findByRole("link", { name: "Your reading order" });
    await waitFor(() => expect(api.read).toBe(false));
    expect(screen.queryByTestId("match-mark-0")).toBeNull();
  });

  test("are not marked when the flag is off", async () => {
    const api = mockReader(launchPack, { alreadyRead: true });
    renderAt(AT);
    await screen.findByRole("link", { name: "Read by transcript" });
    expect(screen.queryByTestId("match-mark-0")).toBeNull();
    expect(api.entryLists).toEqual([]);
  });
});

describe("Reading an entry on its page", () => {
  const AT = `/cases/${CASE_ID}/read/118?entry=${ENTRY}`;

  test("from a group the page's button is 'I've read this page', as everywhere, and reads the entry, then opens the suggestions", async () => {
    const api = mockReader(launchPack, { flags: { focus_filter: true } });
    const { user } = renderAt(AT);
    await user.click(await screen.findByRole("button", { name: "I've read this page" }));
    await waitFor(() => expect(api.entryReads).toHaveLength(1));
    expect(api.entryReads[0]!.id).toBe(ENTRY);
    expect(typeof api.entryReads[0]!.body.dwell_seconds).toBe("number");
    expect(api.reads).toEqual([]); // not the page's own read: the server logs this one as an entry read
    expect(await screen.findByRole("button", { name: "Next page" })).toBeInTheDocument();
    await waitFor(() => expect(api.factRequests).toBeGreaterThan(0));
  });

  test("while it is being saved the button waits, so one tap logs one read", async () => {
    let release = () => {};
    const api = mockReader(launchPack, { flags: { focus_filter: true }, holdEntryRead: new Promise<void>((resolve) => (release = resolve)) });
    const { user } = renderAt(AT);
    const button = await screen.findByRole("button", { name: "I've read this page" });
    await user.click(button);
    await waitFor(() => expect(api.entryReads).toHaveLength(1));
    expect(screen.getByRole("button", { name: "I've read this page" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "I've read this page" }));
    release();
    await screen.findByRole("button", { name: "Next page" });
    expect(api.entryReads).toHaveLength(1);
  });

  test("an entry that no longer exists (split after the sorting) falls back to reading the page", async () => {
    const api = mockReader(launchPack, { flags: { focus_filter: true }, entryReadRefused: { status: 404, code: "not_found" } });
    const { user } = renderAt(AT);
    await user.click(await screen.findByRole("button", { name: "I've read this page" }));
    await waitFor(() => expect(api.reads).toHaveLength(1));
    expect(await screen.findByRole("button", { name: "Next page" })).toBeInTheDocument();
  });

  test("the button waits for the page picture, so the server has sent it before the entry is read", async () => {
    let show = () => {};
    const api = mockReader(launchPack, { flags: { focus_filter: true }, holdImage: new Promise<void>((resolve) => (show = resolve)) });
    const { user } = renderAt(AT);
    const button = await screen.findByRole("button", { name: "I've read this page" });
    expect(button).toBeDisabled();
    await user.click(button);
    expect(api.entryReads).toEqual([]);
    show();
    await waitFor(() => expect(screen.getByRole("button", { name: "I've read this page" })).toBeEnabled());
  });

  test("without an entry in the address the page's button reads the page as it always did", async () => {
    const api = mockReader(launchPack, { flags: { focus_filter: true } });
    const { user } = renderAt(`/cases/${CASE_ID}/read/118`);
    await user.click(await screen.findByRole("button", { name: "I've read this page" }));
    await waitFor(() => expect(api.reads).toHaveLength(1));
    expect(api.entryReads).toEqual([]);
  });

  test("with the flag off an entry in the address is ignored", async () => {
    const api = mockReader(launchPack);
    const { user } = renderAt(AT);
    await user.click(await screen.findByRole("button", { name: "I've read this page" }));
    await waitFor(() => expect(api.reads).toHaveLength(1));
    expect(api.entryReads).toEqual([]);
  });
});
