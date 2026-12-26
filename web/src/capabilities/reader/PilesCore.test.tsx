// Screen 9c, decision 0048: "Must read in full" as one list with how much of it is read, how each search went in plain
// words, and why an entry is here on its own page once that page is read (rule 3), without opening the list again.
import { screen, waitFor, within } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { parse } from "yaml";
import { hasMessage } from "../../foundation/i18n";
import { forgetPages } from "../../foundation/lib/pageImageCache";
import type { Schemas } from "../../foundation/platform-client";
import { fixturePack, launchPack } from "../../test/fixtures";
import { apiError, http, json, server } from "../../test/api";
import { axeViolations, renderAt } from "../../test/render";
import { CASE_ID } from "./testData";
import { mockReader } from "./testing";
import "./index";

const C = `/v1/cases/${CASE_ID}`;
const PATH = `/cases/${CASE_ID}/read/reading-order`;
const TERM = "11111111-1111-4111-8111-111111111111";
type Entry = Schemas["PileEntry"];
type Search = Schemas["FocusSearchOut"];

const entry = (n: number, over: Partial<Entry> = {}): Entry => ({
  id: `00000000-0000-4000-8000-00000000000${n}`,
  kind: "consultation",
  event_date: "2021-03-03",
  band: "match",
  first_page: 10 + n,
  last_page: 10 + n,
  read: false,
  matched: [],
  core: false,
  core_reason: null,
  routes: [],
  locked: true,
  raises: [],
  ...over,
});
const core = (n: number, over: Partial<Entry> = {}) => entry(n, { core: true, core_reason: "period", ...over });
const raise = (over: Partial<Schemas["RaiseOut"]>): Schemas["RaiseOut"] => ({ route: "rules", reason_key: null, label: null, mention: null, term_id: null, word_ids: [], ...over });

interface Lists {
  core: Entry[];
  total: number;
  read: number;
  pile?: Entry[];
  next?: number | null;
  status?: Schemas["PileList"]["status"];
}

function mockLists(pack: Schemas["CasePack"], lists: Lists, searches: Array<Pick<Search, "route" | "status">> = []): URLSearchParams[] {
  mockReader(pack, { flags: { focus_filter: true } });
  const asked: URLSearchParams[] = [];
  server.use(
    http.get(`${C}/entries`, ({ request }) => {
      const query = new URL(request.url).searchParams;
      asked.push(query);
      const inCore = query.get("core") === "true";
      const from = Number(query.get("cursor") ?? 0);
      const limit = Number(query.get("limit") ?? 100);
      const all = inCore ? lists.core : (lists.pile ?? []);
      return json({
        status: lists.status ?? "ready",
        focus_version: 1,
        counts: { match: 4, possible: 0, always: 0, unreadable: 0, none: 0, unsorted: 0 },
        terms: [{ id: TERM, term: "tiredness" }],
        entries: all.slice(from, from + limit),
        next_cursor: from === 0 && limit > 1 ? (lists.next ?? null) : null,
        ...(inCore ? { core_total: lists.total, core_read: lists.read } : {}),
      });
    }),
    http.get(`${C}/focus/searches`, () =>
      json({ focus_version: 1, searches: searches.map((s) => ({ considered: 0, raised: 0, not_covered: 0, ...s })) }),
    ),
  );
  return asked;
}
const tabs = async () => within(await screen.findByRole("navigation", { name: "Groups of entries" }));

describe.each([
  { name: "launch packs", pack: launchPack },
  { name: "fixture packs", pack: fixturePack },
])("Must read in full, under the $name", ({ pack }) => {
  test("is the first list and opens first, with how many of them are read", async () => {
    mockLists(pack, { core: [core(3, { band: "none" }), core(4, { read: true, locked: false })], total: 12, read: 3 }, [{ route: "words", status: "ran" }]);
    const { container } = renderAt(PATH);
    expect(await screen.findByLabelText("Entry on page 13")).toBeVisible();
    const links = (await tabs()).getAllByRole("link");
    expect(links[0]).toHaveTextContent("Must read in full");
    expect(screen.getByRole("heading", { level: 2, name: "Must read in full" }).parentElement).toHaveTextContent("3 of 12 read");
    expect(links[0]).toHaveAttribute("aria-current", "page");
    expect(links[0]).toHaveAttribute("href", `${PATH}?group=core`);
    expect(links.filter((l) => l.hasAttribute("aria-current"))).toHaveLength(1);
    expect(within(screen.getByRole("region", { name: "Must read in full" })).getAllByRole("article")).toHaveLength(2);
    expect(screen.getByText(/The entries to read in full are in the first group/)).toBeVisible(); // one name for them
    expect(await axeViolations(container)).toEqual([]);
  });
});

describe("Must read in full", () => {
  test("its count stands on the other groups too, and they open by their address", async () => {
    const asked = mockLists(launchPack, { core: [core(3)], total: 12, read: 3, pile: [entry(1)] });
    renderAt(`${PATH}?group=match`);
    expect(await screen.findByLabelText("Entry on page 11")).toBeVisible();
    await waitFor(async () => expect((await tabs()).getAllByRole("link")[0]).toHaveTextContent("3 of 12 read"));
    expect((await tabs()).getByRole("link", { name: /Read first/ })).toHaveAttribute("aria-current", "page");
    expect(screen.queryByLabelText("Entry on page 13")).toBeNull();
    expect(asked.some((q) => q.get("core") === "true")).toBe(true);
  });

  test("with nothing that must be read in full the first group opens, and the list says so when opened", async () => {
    mockLists(launchPack, { core: [], total: 0, read: 0, pile: [entry(1)] });
    const { unmount } = renderAt(PATH);
    expect(await screen.findByLabelText("Entry on page 11")).toBeVisible();
    expect((await tabs()).getByRole("link", { name: /Read first/ })).toHaveAttribute("aria-current", "page");
    unmount();
    renderAt(`${PATH}?group=core`);
    expect(await screen.findByText("Nothing in this group.")).toBeVisible();
  });

  test("shows the rest of a long list as part of the same list", async () => {
    const asked = mockLists(launchPack, { core: [core(3), core(4), core(5)], total: 3, read: 0, next: 2 });
    const { user } = renderAt(`${PATH}?group=core`);
    await user.click(await screen.findByRole("button", { name: "Show more" }));
    await waitFor(() => expect(asked.some((q) => q.get("core") === "true" && q.get("cursor") === "2")).toBe(true));
    expect(screen.queryByText(/some may need reading in full/)).toBeNull();
  });
});

describe("How each search went", () => {
  test("is said in plain words, one line for each search", async () => {
    mockLists(launchPack, { core: [core(3)], total: 1, read: 0 }, [
      { route: "words", status: "ran" },
      { route: "codes", status: "partial" },
      { route: "meaning", status: "failed" },
      { route: "rules", status: "off" },
      { route: "ai_read", status: "not_finished" },
    ]);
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
    mockLists(launchPack, { core: [core(3)], total: 1, read: 0 }, [{ route: "codes", status: "nothing" }]);
    renderAt(PATH);
    expect(await screen.findByText("Search for codes in the records: This search had nothing to look for")).toBeInTheDocument(); // folded away
  });

  test("while the records are being sorted, or when that failed, it is still said", async () => {
    mockLists(launchPack, { core: [], total: 0, read: 0, status: "scoring" }, [{ route: "words", status: "not_finished" }]);
    const { unmount } = renderAt(PATH);
    expect(await screen.findByText("Search for your words: Still running")).toBeVisible();
    unmount();
    mockLists(launchPack, { core: [], total: 0, read: 0, status: "failed" }, [{ route: "words", status: "not_finished" }]);
    renderAt(PATH);
    expect(await screen.findByText("Search for your words: This search did not finish")).toBeVisible();
    expect(screen.queryByText(/Still running/)).toBeNull();
  });

  test("nothing is said when nothing was recorded, and a failure to ask is said", async () => {
    mockLists(launchPack, { core: [core(3)], total: 1, read: 0 });
    const { unmount } = renderAt(PATH);
    await screen.findByLabelText("Entry on page 13");
    expect(screen.queryByRole("list", { name: "How the searches went" })).toBeNull();
    unmount();
    mockLists(launchPack, { core: [core(3)], total: 1, read: 0 });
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

  const unread = core(1, { first_page: 118, last_page: 118, routes: ["rules"] });
  const opened: Entry = { ...unread, read: true, locked: false, raises: [raise({ reason_key: "test_result", label: "Test result", word_ids: ["p118w1a", "p118w1b"] })] };

  test("each row's link names its entry, whichever list it is in, so its page can ask for it by its id", async () => {
    mockLists(launchPack, { core: [core(3), core(4)], total: 2, read: 0, pile: [entry(1), entry(2, { routes: ["codes"] })] });
    const { unmount } = renderAt(PATH);
    const query = async (page: number) =>
      Object.fromEntries(new URL(within(await screen.findByLabelText(`Entry on page ${page}`)).getByRole("link").getAttribute("href")!, "http://x").searchParams);
    expect(await query(14)).toEqual({ entry: core(4).id });
    unmount();
    renderAt(`${PATH}?group=match`);
    expect(await query(12)).toEqual({ entry: entry(2).id });
  });

  function openPage(sent: () => Entry[]) {
    const api = mockReader(launchPack, { flags: { focus_filter: true } });
    const asked: URLSearchParams[] = [];
    server.use(
      http.get(`${C}/entries`, ({ request }) => {
        asked.push(new URL(request.url).searchParams);
        return json({ status: "ready", focus_version: 1, counts: {}, terms: [{ id: TERM, term: "tiredness" }], entries: sent(), next_cursor: null, core_total: 1, core_read: 0 });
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
    const why = await screen.findByRole("list", { name: "Why this is here" });
    expect(within(why).getByText("Search by set rules: Test result")).toBeVisible();
    expect(await screen.findByTestId("match-mark-0")).toBeInTheDocument();
    expect(Object.fromEntries(asked[0]!)).toEqual({ entry_id: unread.id }); // by its id: its place may have changed since
  });

  test("an answer that is still locked, or for another entry, shows nothing", async () => {
    for (const wrong of [{ ...unread, raises: opened.raises }, { ...opened, id: core(9).id }]) {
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
  const shown = async (raises: Array<Schemas["RaiseOut"]>) => {
    mockLists(launchPack, { core: [core(1, { read: true, locked: false, routes: ["meaning"], raises })], total: 1, read: 1 });
    const { unmount } = renderAt(PATH);
    const why = within(await screen.findByLabelText("Entry on page 11")).getByRole("list", { name: "Why this is here" });
    const lines = within(why).getAllByRole("listitem").map((li) => li.textContent!.replace("Search by meaning: ", ""));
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
