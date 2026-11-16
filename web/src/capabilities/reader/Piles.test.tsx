// Screen 9c, Reading by what matters (decision 0039, flag `focus_filter`): the piles, one "I've read this" for each
// entry, the spot check of the "not matched" pile. The server sorts and records; nothing is hidden and page order is
// one tap away. Under both pack sets.
import { act, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { FakeEventSource, liveJob } from "../../test/eventSource";
import type { Schemas } from "../../foundation/platform-client";
import { fixturePack, launchPack } from "../../test/fixtures";
import { apiError, http, json, server } from "../../test/api";
import { axeViolations, renderAt } from "../../test/render";
import { CASE_ID } from "./testData";
import { mockReader } from "./testing";
import "./index";

const C = `/v1/cases/${CASE_ID}`;
const PATH = `/cases/${CASE_ID}/read/piles`;
const TERM = "11111111-1111-4111-8111-111111111111";
const id = (n: number) => `00000000-0000-4000-8000-00000000000${n}`;

type Entry = Schemas["PileEntry"];
const entry = (n: number, over: Partial<Entry> = {}): Entry => ({
  id: id(n),
  kind: "consultation",
  event_date: "2021-03-03",
  band: "match",
  first_page: 10 + n,
  last_page: 10 + n,
  read: false,
  matched: [{ term_id: TERM, page_no: 10 + n, word_ids: ["w1", "w2"] }],
  ...over,
});

const COUNTS = { match: 2, possible: 1, always: 1, unreadable: 3, none: 6 };

interface Piles {
  status: Schemas["PileList"]["status"];
  entries: Record<string, Entry[]>;
  spot: Schemas["FocusSpotCheckOut"];
  addStatus?: number;
}
interface Log {
  lists: string[];
  reads: Array<{ id: string; body: Record<string, unknown> }>;
  draws: number;
  answers: Array<{ id: string; body: Record<string, unknown> }>;
  adds: Array<Record<string, unknown>>;
}

const NO_SPOT: Schemas["FocusSpotCheckOut"] = { drawn: false, answered: false, focus_version: 1, entries: [] };
const spotEntry = (n: number, answer: "relevant" | "not_relevant" | null = null) => ({
  id: id(n),
  kind: "note",
  event_date: null,
  first_page: 40 + n,
  last_page: 40 + n,
  answer,
});

function mockPiles(pack: Schemas["CasePack"], state: Partial<Piles> = {}): { log: Log; state: Piles } {
  mockReader(pack, { flags: { focus_filter: true } });
  const now: Piles = {
    status: "ready",
    entries: { match: [entry(1), entry(2)], none: [entry(5, { band: "none", matched: [] })] },
    spot: NO_SPOT,
    ...state,
  };
  const log: Log = { lists: [], reads: [], draws: 0, answers: [], adds: [] };
  server.use(
    http.get(`${C}/entries`, ({ request }) => {
      const query = new URL(request.url).searchParams;
      log.lists.push(query.toString());
      const pile = query.get("pile") ?? "match";
      return json({
        status: now.status,
        focus_version: 1,
        counts: COUNTS,
        terms: [{ id: TERM, term: "anaemia" }],
        entries: now.status === "ready" ? (now.entries[pile] ?? []) : [],
        next_cursor: null,
      });
    }),
    http.post(`${C}/entries/:entryId/read`, async ({ params, request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      log.reads.push({ id: String(params.entryId), body });
      return json({ entry_id: params.entryId, pages_read: [11], read: true });
    }),
    http.get(`${C}/focus/spot-check`, () => json(now.spot)),
    http.post(`${C}/focus/spot-check`, () => {
      log.draws += 1;
      now.spot = { drawn: true, answered: false, focus_version: 1, entries: [spotEntry(7), spotEntry(8)] };
      return json(now.spot);
    }),
    http.put(`${C}/focus/spot-check/answers/:entryId`, async ({ params, request }) => {
      const body = (await request.json()) as { answer: "relevant" | "not_relevant" };
      log.answers.push({ id: String(params.entryId), body });
      const entries = now.spot.entries.map((e) => (e.id === params.entryId ? { ...e, answer: body.answer } : e));
      now.spot = { ...now.spot, entries, answered: entries.every((e) => e.answer !== null) };
      return json({ ...now.spot, offer_add_word: body.answer === "relevant" });
    }),
    http.post(`${C}/focus/spot-check/add-word`, async ({ request }) => {
      log.adds.push((await request.json()) as Record<string, unknown>);
      if (now.addStatus === 503) return apiError(503, "not_available");
      return json({ focus_version: 2 });
    }),
  );
  return { log, state: now };
}

describe.each([
  { name: "launch packs", pack: launchPack },
  { name: "fixture packs", pack: fixturePack },
])("Reading by what matters under the $name", ({ pack }: { pack: Schemas["CasePack"] }) => {
  test("shows the groups with their counts and the entries of the first, naming the words that matched", async () => {
    mockPiles(pack);
    const { container } = renderAt(PATH);
    expect(await screen.findByRole("heading", { level: 1, name: "Read what matters first" })).toBeVisible();
    const groups = screen.getByRole("navigation", { name: "Groups of entries" });
    expect(within(groups).getByRole("link", { name: /Matches your words/ })).toHaveTextContent("2");
    expect(within(groups).getByRole("link", { name: /Not matched/ })).toHaveTextContent("6");
    expect(within(groups).getByRole("link", { name: /Matches your words/ })).toHaveAttribute("aria-current", "page");
    const first = await screen.findByLabelText("Entry on page 11");
    expect(within(first).getByText("anaemia")).toBeVisible();
    expect(screen.getByLabelText("Entry on page 12")).toBeVisible();
    expect(screen.getByRole("link", { name: "Show all in page order" })).toHaveAttribute("href", `/cases/${CASE_ID}/read`);
    expect(await axeViolations(container)).toEqual([]);
  });

  test("an entry's link opens its page with the matched words and the term in the address", async () => {
    mockPiles(pack);
    renderAt(PATH);
    const first = await screen.findByLabelText("Entry on page 11");
    const href = within(first).getByRole("link", { name: "Read page 11" }).getAttribute("href")!;
    const url = new URL(href, "http://x");
    expect(url.pathname).toBe(`/cases/${CASE_ID}/read/11`);
    expect(url.searchParams.get("match")).toBe("w1,w2");
    expect(url.searchParams.get("term")).toBe("anaemia");
  });

  test("another group is asked for by its address, and the group of pages that could not be read goes to that flow", async () => {
    const { log } = mockPiles(pack);
    renderAt(`${PATH}?pile=none`);
    expect(await screen.findByLabelText("Entry on page 15")).toBeVisible();
    expect(log.lists.some((q) => q.includes("pile=none"))).toBe(true);
    expect(screen.getByRole("link", { name: /Could not be read reliably/ })).toHaveAttribute("href", `/cases/${CASE_ID}/read/couldnt-read`);
    expect(screen.getByRole("link", { name: /Might matter/ })).toHaveAttribute("href", `${PATH}?pile=possible`);
  });

  test("one 'I've read this' for an entry sends how long it was there and then says it is read", async () => {
    const { log } = mockPiles(pack);
    const { user } = renderAt(PATH);
    const first = await screen.findByLabelText("Entry on page 11");
    await user.click(within(first).getByRole("button", { name: "I've read this" }));
    await waitFor(() => expect(log.reads).toHaveLength(1));
    expect(log.reads[0]!.id).toBe(id(1));
    expect(typeof log.reads[0]!.body.dwell_seconds).toBe("number");
    expect(await within(first).findByText("You've read this")).toBeVisible();
    expect(within(first).queryByRole("button", { name: "I've read this" })).toBeNull();
    expect(within(screen.getByLabelText("Entry on page 12")).getByRole("button", { name: "I've read this" })).toBeVisible();
  });

  test("an entry already read shows as read with no button", async () => {
    mockPiles(pack, { entries: { match: [entry(1, { read: true })] } });
    renderAt(PATH);
    const first = await screen.findByLabelText("Entry on page 11");
    expect(within(first).getByText("You've read this")).toBeVisible();
    expect(within(first).queryByRole("button", { name: "I've read this" })).toBeNull();
  });

  test.each([
    ["scoring", "We're sorting your records by what matters. You can read in page order meanwhile."],
    ["failed", "We couldn't sort your records this time. You can read them in page order."],
    ["none", "No words have been chosen yet, so your records are in page order."],
  ] as const)("while the status is %s it says so, lists no entries and offers page order", async (status, words) => {
    mockPiles(pack, { status });
    renderAt(PATH);
    expect(await screen.findByText(words)).toBeVisible();
    expect(screen.queryByLabelText(/^Entry on page/)).toBeNull();
    expect(screen.getByRole("link", { name: "Show all in page order" })).toHaveAttribute("href", `/cases/${CASE_ID}/read`);
  });

  test("when the sorting finishes the case stream makes it load again, without asking over and over", async () => {
    const { log, state } = mockPiles(pack, { status: "scoring" });
    renderAt(PATH);
    await screen.findByText("We're sorting your records by what matters. You can read in page order meanwhile.");
    await waitFor(() => expect(FakeEventSource.open()).toHaveLength(1));
    const before = log.lists.length;
    state.status = "ready";
    act(() => FakeEventSource.open()[0]!.emitJobs([liveJob({ kind: "score_focus", status: "done" })]));
    expect(await screen.findByLabelText("Entry on page 11")).toBeVisible();
    expect(log.lists.length).toBeGreaterThan(before);
  });

  test("with the flag off the screen sends the reader to reading page by page", async () => {
    mockReader(pack); // no flags
    const { router } = renderAt(PATH);
    await waitFor(() => expect(router.state.location.pathname).toBe(`/cases/${CASE_ID}/read`));
  });

  test("an empty group says so", async () => {
    mockPiles(pack, { entries: { match: [] } });
    renderAt(PATH);
    expect(await screen.findByText("Nothing in this group.")).toBeVisible();
  });
});

describe("The spot check of the not matched group", () => {
  test("is offered there, draws some entries, takes an answer for each and says when it is done", async () => {
    const { log } = mockPiles(launchPack);
    const { user, container } = renderAt(`${PATH}?pile=none`);
    await user.click(await screen.findByRole("button", { name: "Show me some entries" }));
    expect(log.draws).toBe(1);
    const one = await screen.findByLabelText("Entry on page 47");
    expect(within(one).getByRole("link", { name: "Read page 47" })).toBeVisible();
    await user.click(within(one).getByRole("button", { name: "Doesn't matter" }));
    await waitFor(() => expect(log.answers).toEqual([{ id: id(7), body: { answer: "not_relevant" } }]));
    const two = await screen.findByLabelText("Entry on page 48");
    await user.click(within(two).getByRole("button", { name: "This matters" }));
    expect(await screen.findByText("Spot check done. Thank you.")).toBeVisible();
    expect(await axeViolations(container)).toEqual([]);
  });

  test("shows a draw that was already made, with the answers given", async () => {
    mockPiles(launchPack, { spot: { drawn: true, answered: false, focus_version: 1, entries: [spotEntry(7, "not_relevant"), spotEntry(8)] } });
    renderAt(`${PATH}?pile=none`);
    const one = await screen.findByLabelText("Entry on page 47");
    expect(within(one).getByText("You said it doesn't matter")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Show me some entries" })).toBeNull();
  });

  test("is not offered in the other groups", async () => {
    mockPiles(launchPack);
    renderAt(PATH);
    await screen.findByLabelText("Entry on page 11");
    expect(screen.queryByRole("button", { name: "Show me some entries" })).toBeNull();
  });

  test("'This matters' offers to add a word, and adding it says the records are being sorted again", async () => {
    const { log } = mockPiles(launchPack);
    const { user } = renderAt(`${PATH}?pile=none`);
    await user.click(await screen.findByRole("button", { name: "Show me some entries" }));
    await user.click(within(await screen.findByLabelText("Entry on page 47")).getByRole("button", { name: "This matters" }));
    await user.type(await screen.findByLabelText("Word to add"), "ferritin");
    await user.click(screen.getByRole("button", { name: "Add word" }));
    expect(await screen.findByText("Word added. We're sorting your records again.")).toBeVisible();
    expect(log.adds).toEqual([{ term: "ferritin" }]);
  });

  test("when adding a word is not available yet it says so and keeps the answer", async () => {
    const { log } = mockPiles(launchPack, { addStatus: 503 });
    const { user } = renderAt(`${PATH}?pile=none`);
    await user.click(await screen.findByRole("button", { name: "Show me some entries" }));
    await user.click(within(await screen.findByLabelText("Entry on page 47")).getByRole("button", { name: "This matters" }));
    await user.type(await screen.findByLabelText("Word to add"), "ferritin");
    await user.click(screen.getByRole("button", { name: "Add word" }));
    expect(await screen.findByText("Adding a word isn't available yet.")).toBeVisible();
    expect(log.answers).toHaveLength(1);
  });
});
