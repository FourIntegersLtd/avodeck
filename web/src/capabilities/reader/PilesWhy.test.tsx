// Screen 9c and an entry's page, decision 0048 and seventh review C: how each search went in plain words, why an entry
// is here once its page is read (rule 3), and the words the screen may use.
import { screen, waitFor, within } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { parse } from "yaml";
import { hasMessage } from "../../foundation/i18n";
import { forgetPages } from "../../foundation/lib/pageImageCache";
import type { Schemas } from "../../foundation/platform-client";
import { launchPack } from "../../test/fixtures";
import { apiError, http, json, server } from "../../test/api";
import { renderAt } from "../../test/render";
import { mockOrder, orderEntry } from "./readingOrderMock";
import { CASE_ID } from "./testData";
import { mockReader } from "./testing";
import { WORDS } from "./words";
import "./index";

const C = `/v1/cases/${CASE_ID}`;
const PATH = `/cases/${CASE_ID}/read/reading-order`;
type Raise = NonNullable<Schemas["PileEntry"]["raises"]>[number];

const raise = (over: Partial<Raise>): Raise => ({ route: "rules", reason_key: null, label: null, mention: null, term_id: null, term: null, word_ids: [], ...over });
const readEntry = (page: number, raises: Raise[]) => orderEntry(page, { read: true, kind: "consultation", raises });
const why = async (page: number) => within(await screen.findByLabelText(`Entry on page ${page}`)).getByRole("list", { name: "Why this is here" });

function searches(statuses: Array<[string, string]>) {
  server.use(http.get(`${C}/focus/searches`, () => json({ focus_version: 1, searches: statuses.map(([route, status]) => ({ route, status, considered: 0, raised: 0, not_covered: 0 })) })));
}

describe("How each search went", () => {
  test("is said in plain words, one line for each search", async () => {
    mockOrder([orderEntry(13)]);
    searches([["words", "ran"], ["codes", "partial"], ["meaning", "failed"], ["rules", "off"], ["ai_read", "not_finished"]]);
    const { unmount } = renderAt(PATH);
    const list = await screen.findByRole("list", { name: "How the searches went" });
    expect(within(list).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "Search for your words: This search ran",
      "Search for codes in the records: This search ran on part of the records",
      "Search by meaning: This search did not run",
      "Search by set rules: This search is switched off",
      "Suggested for reading: Still running",
    ]);
    unmount();
    // a search that had nothing to look for is not one that is switched off
    mockOrder([orderEntry(13)]);
    searches([["codes", "nothing"]]);
    renderAt(PATH);
    expect(await screen.findByText("Search for codes in the records: This search had nothing to look for")).toBeInTheDocument(); // folded away
  });

  test("while the records are being sorted, or when that failed, it is still said", async () => {
    mockOrder([], { status: "scoring" });
    searches([["words", "not_finished"]]);
    const { unmount } = renderAt(PATH);
    expect(await screen.findByText("Search for your words: Still running")).toBeVisible();
    unmount();
    mockOrder([], { status: "failed" });
    searches([["words", "not_finished"]]);
    renderAt(PATH);
    expect(await screen.findByText("Search for your words: This search did not finish")).toBeVisible();
    expect(screen.queryByText(/Still running/)).toBeNull();
  });

  test("nothing is said when nothing was recorded, and a failure to ask is said", async () => {
    mockOrder([orderEntry(13)]);
    const { unmount } = renderAt(PATH);
    await screen.findByLabelText("Entry on page 13");
    expect(screen.queryByRole("list", { name: "How the searches went" })).toBeNull();
    unmount();
    mockOrder([orderEntry(13)]);
    server.use(http.get(`${C}/focus/searches`, () => apiError(500, "server_error")));
    renderAt(PATH);
    expect(await screen.findByText("We couldn't load how each search went. Reload this page to try again.")).toBeVisible();
    expect(screen.getByLabelText("Entry on page 13")).toBeVisible();
  });
});

describe("Why an entry is here, on its own page", () => {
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

  const unread = orderEntry(118);
  const opened = readEntry(118, [raise({ reason_key: "test_result", label: "Test result", word_ids: ["p118w1a", "p118w1b"] })]);

  test("each row's link names its entry, so its page can ask for it by its id", async () => {
    mockOrder([orderEntry(14)]);
    renderAt(PATH);
    const href = within(await screen.findByLabelText("Entry on page 14")).getByRole("link").getAttribute("href")!;
    expect(Object.fromEntries(new URL(href, "http://x").searchParams)).toEqual({ entry: orderEntry(14).id });
  });

  function openPage(sent: () => Array<Schemas["PileEntry"]>) {
    const api = mockReader(launchPack, { flags: { focus_filter: true } });
    const asked: URLSearchParams[] = [];
    server.use(
      http.get(`${C}/entries`, ({ request }) => {
        asked.push(new URL(request.url).searchParams);
        return json({ status: "ready", focus_version: 1, counts: {}, entries: sent(), next_cursor: null });
      }),
    );
    return { api, asked };
  }
  const AT = `/cases/${CASE_ID}/read/118?entry=${unread.id}`;

  test("nothing is asked for or shown before the read; the reasons and the marked words come with it", async () => {
    let read = false;
    const { asked } = openPage(() => [read ? opened : unread]);
    server.use(
      http.post(`${C}/entries/:id/read`, ({ params }) => {
        read = true;
        return json({ entry_id: params.id, pages_read: [118], read: true });
      }),
      http.get(`${C}/pages/:n/facts`, () => (read ? json({ facts: [], total: 0, done: 0, highlights: [], reassigned: false, needs_check: false }) : apiError(423, "blind_read"))),
      http.get(`${C}/pages/:n/words`, () =>
        read ? json({ words: [{ word_id: "p118w1a", text: "x", box: { x0: 0.1, y0: 0.1, x1: 0.2, y1: 0.2 } }], reading: "x" }) : apiError(423, "blind_read"),
      ),
    );
    const { user } = renderAt(AT);
    const button = await screen.findByRole("button", { name: "I've read this page" });
    await waitFor(() => expect(button).toBeEnabled());
    expect(asked).toEqual([]);
    expect(screen.queryByRole("list", { name: "Why this is here" })).toBeNull();
    await user.click(button);
    const list = await screen.findByRole("list", { name: "Why this is here" });
    expect(within(list).getByText("Search by set rules: Test result")).toBeVisible();
    expect(await screen.findByTestId("match-mark-0")).toBeInTheDocument();
    expect(Object.fromEntries(asked[0]!)).toEqual({ entry_id: unread.id }); // by its id: its place may have changed since
  });

  test("an answer that is still unread, or for another entry, shows nothing", async () => {
    for (const wrong of [{ ...unread, raises: opened.raises }, { ...opened, id: orderEntry(9).id }]) {
      forgetPages();
      const { api, asked } = openPage(() => [wrong]);
      const { user, unmount } = renderAt(AT);
      const button = await screen.findByRole("button", { name: "I've read this page" });
      await waitFor(() => expect(button).toBeEnabled());
      await user.click(button);
      await waitFor(() => expect(asked.length).toBeGreaterThan(0));
      await waitFor(() => expect(api.factRequests).toBeGreaterThan(0));
      expect(screen.queryByRole("list", { name: "Why this is here" })).toBeNull();
      expect(screen.queryByTestId("match-mark-0")).toBeNull();
      unmount();
    }
  });
});

describe("The names of the reasons", () => {
  const shown = async (raises: Raise[]) => {
    mockOrder([readEntry(11, raises)]);
    const { unmount } = renderAt(PATH);
    const lines = within(await why(11)).getAllByRole("listitem").map((li) => li.textContent!.replace("Search by meaning: ", ""));
    unmount();
    return lines;
  };

  test("are the words sent with the reason: the pack's, whatever they are", async () => {
    expect(await shown([raise({ route: "meaning", reason_key: "zz_alpha_signs", label: "zz alpha signs" })])).toEqual(["zz alpha signs"]);
  });

  test("the three the searches add themselves have words here", async () => {
    const own = ["listed_code", "page_meaning", "issue_text"].map((k) => raise({ route: "meaning", reason_key: k }));
    expect(await shown(own)).toEqual(["A code on the list for this issue", "The page as a whole", "Your own words for the issue"]);
  });

  test("one with no words says a search raised it, and is never shown as its key", async () => {
    for (const key of ["zz_not_named_yet", "test_result", "toString"]) {
      expect(await shown([raise({ route: "meaning", reason_key: key })])).toEqual(["Raised by a search"]);
    }
  });

  test("the expert's word and how it was mentioned are said once", async () => {
    const found = raise({ route: "words", term: "tiredness", mention: "negated" });
    expect(await shown([found, found])).toEqual(['Search for your words: "tiredness" (recorded as absent)']);
  });

  test("no pack's reasons are written into the screens (rule 11)", () => {
    const keys = ["specialty/general-practice", "_fixtures/specialty/zz-specialty"].flatMap((where) => {
      const pack = parse(readFileSync(join(__dirname, `../../../../packs/${where}/focus_topics.yaml`), "utf8")) as {
        topics: Array<{ sub_queries?: Array<{ key: string }> }>;
        raise_reasons: Array<{ key: string }>;
      };
      return [...pack.raise_reasons, ...pack.topics.flatMap((x) => x.sub_queries ?? [])].map((x) => x.key);
    });
    expect(keys.length).toBeGreaterThan(10);
    expect(keys.filter((k) => hasMessage(`focus.reason.${k}`) || hasMessage(`reader.piles.reason_${k}`))).toEqual([]);
  });
});

describe("The words the screen may use", () => {
  const BANNED = /relevan|\bscor(e|es|ed|ing)\b|%|per ?cent|\bmatters? first\b|\bmight matter\b/i;
  // The question the expert is asked about a page we couldn't read (screen 10), and two plain measures: zoom and how
  // much of a transcript is done. None of them rates an entry.
  const ALLOWED = ["unreadable.relevance", "unreadable.nothing", "read.zoom_level", "transcript.retry_progress"];

  test("no reader words rate an entry or call it relevant", () => {
    const bad = Object.entries(WORDS).filter(([k, v]) => BANNED.test(v) && !ALLOWED.includes(k));
    expect(bad).toEqual([]);
  });

  test("nor does the screen, in either list or the check", async () => {
    for (const group of ["to_read", "other", "check"]) {
      mockOrder([
        orderEntry(11, { list: "to_read", sort_order: 1 }),
        readEntry(12, [raise({ route: "ai_read", reason_key: "condition", label: "Condition" })]),
        orderEntry(13),
      ]);
      const { container, unmount } = renderAt(`${PATH}?group=${group}`);
      await screen.findByRole("navigation", { name: "Groups of entries" });
      expect(container.textContent).not.toMatch(BANNED);
      unmount();
    }
  });
});

test("an entry not read yet is marked apart from one that is read (its colour is checked in a real browser)", async () => {
  mockOrder([orderEntry(13), orderEntry(14, { read: true })]);
  renderAt(PATH);
  expect(await screen.findByText("Not read yet")).toHaveClass("rd-pile-entry__read--not");
  expect(screen.getByText("You've read this")).not.toHaveClass("rd-pile-entry__read--not");
});
