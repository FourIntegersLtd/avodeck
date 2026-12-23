// Screen 9c, decision 0048: what must be read in full, why an entry is here (only after its page was read, rule 3), and
// the words the screen may use. The server decides all of it; the screen shows what it was sent.
import { screen, within } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, test } from "vitest";
import { parse } from "yaml";
import { hasMessage, t } from "../../foundation/i18n";
import type { Schemas } from "../../foundation/platform-client";
import { fixturePack, launchPack } from "../../test/fixtures";
import { http, json, server } from "../../test/api";
import { axeViolations, renderAt } from "../../test/render";
import { CASE_ID, EXPERT_ACTIONS, theCase } from "./testData";
import { mockReader } from "./testing";
import { WORDS } from "./words";
import "./index";

const C = `/v1/cases/${CASE_ID}`;
const PATH = `/cases/${CASE_ID}/read/piles`;
const TERM = "11111111-1111-4111-8111-111111111111";
type Entry = Schemas["PileEntry"];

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
const raise = (over: Partial<Schemas["RaiseOut"]>): Schemas["RaiseOut"] => ({ route: "rules", reason_key: null, mention: null, term_id: null, word_ids: [], ...over });
const open = (raises: Array<Schemas["RaiseOut"]>, over: Partial<Entry> = {}) =>
  entry(1, { read: true, locked: false, routes: [...new Set(raises.map((r) => r.route))], raises, ...over });

function mock(pack: Schemas["CasePack"], entries: Entry[], next: number | null = null): string[] {
  mockReader(pack, { flags: { focus_filter: true } });
  const asked: string[] = [];
  server.use(
    http.get(C, () => json(theCase({ allowed_actions: [...EXPERT_ACTIONS, "focus.spot_check"] }))),
    http.get(`${C}/entries`, ({ request }) => {
      asked.push(new URL(request.url).search);
      const counts = { match: entries.length, possible: 0, always: 0, unreadable: 0, none: 0, unsorted: 0 };
      return json({ status: "ready", focus_version: 1, counts, terms: [{ id: TERM, term: "tiredness" }], entries, next_cursor: next });
    }),
  );
  return asked;
}
const row = (n: number) => screen.findByLabelText(`Entry on page ${10 + n}`);

describe.each([
  { name: "launch packs", pack: launchPack },
  { name: "fixture packs", pack: fixturePack },
])("What to read in full, under the $name", ({ pack }) => {
  test("comes first with a plain reason for each, then what a search raised, then the rest", async () => {
    mock(pack, [
      entry(1),
      entry(2, { routes: ["codes"] }),
      entry(3, { core: true, core_reason: "period", routes: ["words"] }),
      entry(4, { core: true, core_reason: "undated", event_date: null }),
      entry(5, { core: true, core_reason: "kind" }),
      entry(6, { core: true, core_reason: "source" }),
    ]);
    const { container } = renderAt(PATH);
    const full = await screen.findByRole("region", { name: "Read these in full" });
    expect(within(full).getAllByRole("article")).toHaveLength(4);
    for (const [n, why] of [
      [3, "In the dates you set"],
      [4, "It has no date"],
      [5, "This kind of record is always read in full"],
      [6, "Records from this source are always read in full"],
    ] as const) {
      expect(within(await row(n)).getByText(why)).toBeVisible();
    }
    expect(within(screen.getByRole("region", { name: "Found by a search" })).getByLabelText("Entry on page 12")).toBeVisible();
    expect(within(screen.getByRole("region", { name: "Other entries in this group" })).getByLabelText("Entry on page 11")).toBeVisible();
    expect(screen.getAllByRole("article").map((a) => a.getAttribute("aria-label"))).toEqual([13, 14, 15, 16, 12, 11].map((p) => `Entry on page ${p}`));
    expect(await axeViolations(container)).toEqual([]);
  });
});

describe("What to read in full", () => {
  test("a part with no entries has no heading", async () => {
    mock(launchPack, [entry(2, { routes: ["codes"] })]);
    renderAt(PATH);
    await row(2);
    expect(screen.queryByRole("region", { name: "Read these in full" })).toBeNull();
    expect(screen.queryByRole("region", { name: "Other entries in this group" })).toBeNull();
  });

  test("when the list is not all shown it says some of the rest may need reading in full", async () => {
    mock(launchPack, [entry(1)], 500);
    renderAt(PATH);
    expect(await screen.findByText("There are more entries in this group, and some may need reading in full. Choose \"Show more\" to see them.")).toBeVisible();
  });

  test("the list is asked for in the largest part the server gives", async () => {
    const asked = mock(launchPack, [entry(1)]);
    renderAt(PATH);
    await row(1);
    expect(asked[0]).toContain("limit=500");
  });
});

describe("Why an entry is here", () => {
  test("before its page is read: only the search's name and the expert's own words", async () => {
    mock(launchPack, [entry(1, { routes: ["words", "rules"], matched: [{ term_id: TERM, page_no: 11, word_ids: [] }] })]);
    renderAt(PATH);
    const one = await row(1);
    expect(within(one).getByText("Search for your words")).toBeVisible();
    expect(within(one).getByText("Search by set rules")).toBeVisible();
    expect(within(one).getByText("tiredness")).toBeVisible();
    expect(within(one).getByText("Read the page to see more about why it is here.")).toBeVisible();
  });

  test("before its page is read, an AI-read entry says only 'Suggested for reading'", async () => {
    mock(launchPack, [entry(1, { routes: ["ai_read"] })]);
    renderAt(PATH);
    expect(within(await row(1)).getByText("Suggested for reading")).toBeVisible();
  });

  test("a reason sent by mistake while the page is unread is not shown", async () => {
    mock(launchPack, [entry(1, { routes: ["ai_read"], raises: [raise({ route: "ai_read", reason_key: "symptom", mention: "negated" })] })]);
    renderAt(PATH);
    const one = await row(1);
    expect(within(one).queryByText(/Symptom/)).toBeNull();
    expect(within(one).queryByText(/recorded as absent/)).toBeNull();
  });

  test("after its page is read: the reason, the expert's word and how it was mentioned, each once", async () => {
    mock(launchPack, [
      open([
        raise({ route: "words", term_id: TERM, mention: "negated" }),
        raise({ route: "words", term_id: TERM, mention: "negated" }),
        raise({ route: "rules", reason_key: "test_result" }),
        raise({ route: "ai_read", reason_key: "symptom", mention: "historical" }),
        raise({ route: "codes", reason_key: "listed_code", mention: "family" }),
      ]),
    ]);
    renderAt(PATH);
    const why = within(await row(1)).getByRole("list", { name: "Why this is here" });
    expect(within(why).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "Search for your words: \"tiredness\" (recorded as absent)",
      "Search by set rules: Test result",
      "Suggested for reading: Symptom (past history)",
      "Search for codes in the records: A code on the list for this issue (family history)",
    ]);
  });

  test("the page's link carries the words a search other than the expert's words found, without naming a term", async () => {
    mock(launchPack, [open([raise({ reason_key: "test_result", word_ids: ["w7", "w8"] })])]);
    renderAt(PATH);
    const href = within(await row(1)).getByRole("link", { name: "Read page 11" }).getAttribute("href")!;
    const query = new URL(href, "http://x").searchParams;
    expect(query.get("match")).toBe("w7,w8");
    expect(query.has("term_id")).toBe(false);
  });

  test("every reason in the pack's closed list has words, and so do the two the searches add", () => {
    const text = readFileSync(join(__dirname, "../../../../packs/specialty/general-practice/focus_topics.yaml"), "utf8");
    const { raise_reasons } = parse(text) as { raise_reasons: Array<{ key: string; label: string }> };
    expect(raise_reasons.length).toBeGreaterThan(5);
    const keys = [...raise_reasons.map((r) => r.key), "listed_code", "page_meaning"];
    expect(keys.filter((k) => !hasMessage(`focus.reason.${k}`))).toEqual([]);
    expect(raise_reasons.filter((r) => r.label !== `focus.reason.${r.key}`)).toEqual([]);
  });

  test("a reason with no words of its own is shown as plain words, never as a code", async () => {
    mock(fixturePack, [open([raise({ route: "meaning", reason_key: "zz_low_measure" })])]);
    renderAt(PATH);
    expect(within(await row(1)).getByText("Search by meaning: Zz low measure")).toBeVisible();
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
    expect(["symptom", "advice", "listed_code", "page_meaning"].filter((k) => BANNED.test(t(`focus.reason.${k}`)))).toEqual([]);
  });

  test("nor does the screen, in any group", async () => {
    for (const pile of ["match", "possible", "always", "unreadable", "none", "unsorted"]) {
      mock(launchPack, [
        entry(1, { core: true, core_reason: "period", routes: ["meaning", "ai_read"] }),
        entry(2, { read: true, locked: false, routes: ["ai_read"], raises: [raise({ route: "ai_read", reason_key: "condition" })] }),
        entry(3),
      ]);
      const { container, unmount } = renderAt(`${PATH}?pile=${pile}`);
      await row(3);
      expect(container.textContent).not.toMatch(BANNED);
      unmount();
    }
  });
});
