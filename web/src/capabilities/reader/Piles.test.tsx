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
import { CASE_ID, EXPERT_ACTIONS, theCase } from "./testData";
import { mockReader } from "./testing";
import "./index";

const C = `/v1/cases/${CASE_ID}`;
const PATH = `/cases/${CASE_ID}/read/reading-order`;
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
  core: false,
  core_reason: null,
  routes: ["words"],
  locked: false,
  raises: [],
  ...over,
});

const COUNTS = { match: 2, possible: 1, always: 1, unreadable: 3, none: 6 };

interface Piles {
  status: Schemas["PileList"]["status"];
  entries: Record<string, Entry[]>;
  spot: Schemas["FocusSpotCheckOut"];
  addStatus?: number;
  unsorted?: number;
  /** This person may not do the spot check (the case does not list `focus.spot_check` for them). */
  noSpotCheck?: boolean;
  /** Whether the answer to a "relevant" mark offers adding a word (false while setup cannot add one). */
  offerWord?: boolean;
  /** Holds the answer to a spot-check answer until it is called. */
  holdAnswer?: Promise<void>;
}
interface Log {
  lists: string[];
  reads: Array<{ id: string; body: Record<string, unknown> }>;
  draws: number;
  answers: Array<{ id: string; body: Record<string, unknown> }>;
  adds: Array<Record<string, unknown>>;
}

const NO_SPOT: Schemas["FocusSpotCheckOut"] = { drawn: false, answered: false, focus_version: 1, entries: [], sample_size: 100, intended_size: 0, drawn_size: 0, answered_count: 0, waiting_words: [], next_cursor: null };
const spotEntry = (n: number, answer: "relevant" | "not_relevant" | null = null, read = true) => ({
  id: id(n),
  kind: "note",
  event_date: null,
  first_page: 40 + n,
  last_page: 40 + n,
  answer,
  read,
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
    http.get(C, () => json(theCase({ allowed_actions: [...EXPERT_ACTIONS, ...(now.noSpotCheck ? [] : ["focus.spot_check"])] }))),
    http.get(`${C}/entries`, ({ request }) => {
      const query = new URL(request.url).searchParams;
      log.lists.push(query.toString());
      const pile = query.get("pile") ?? "match";
      return json({
        status: now.status,
        focus_version: 1,
        counts: { ...COUNTS, unsorted: now.unsorted ?? 0 },
        terms: [{ id: TERM, term: "anaemia" }],
        entries: now.status === "ready" || now.status === "partial" ? (now.entries[pile] ?? []) : [],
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
      now.spot = { drawn: true, answered: false, focus_version: 1, entries: [spotEntry(7), spotEntry(8)], sample_size: 100, intended_size: 2, drawn_size: 2, answered_count: 0, waiting_words: [], next_cursor: null };
      return json(now.spot);
    }),
    http.put(`${C}/focus/spot-check/answers/:entryId`, async ({ params, request }) => {
      const body = (await request.json()) as { answer: "relevant" | "not_relevant" };
      log.answers.push({ id: String(params.entryId), body });
      await now.holdAnswer;
      const entries = now.spot.entries.map((e) => (e.id === params.entryId ? { ...e, answer: body.answer } : e));
      now.spot = { ...now.spot, entries, answered: entries.every((e) => e.answer !== null), answered_count: entries.filter((e) => e.answer !== null).length };
      return json({ ...now.spot, offer_add_word: body.answer === "relevant" && now.offerWord !== false });
    }),
    http.post(`${C}/focus/spot-check/add-word`, async ({ request }) => {
      const body = (await request.json()) as { term: string };
      log.adds.push(body);
      if (now.addStatus === 503) return apiError(503, "not_available");
      now.spot = { ...now.spot, waiting_words: [...(now.spot.waiting_words ?? []), body.term] };
      return json({ focus_version: 1, waiting_words: now.spot.waiting_words });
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
    expect(await screen.findByRole("heading", { level: 1, name: "Your reading order" })).toBeVisible();
    const groups = screen.getByRole("navigation", { name: "Groups of entries" });
    expect(within(groups).getByRole("link", { name: /Read first/ })).toHaveTextContent("2");
    expect(within(groups).getByRole("link", { name: /No link found by the computer/ })).toHaveTextContent("6");
    expect(within(groups).getByRole("link", { name: /Read first/ })).toHaveAttribute("aria-current", "page");
    const first = await screen.findByLabelText("Entry on page 11");
    expect(within(first).getByText("anaemia")).toBeVisible();
    expect(screen.getByLabelText("Entry on page 12")).toBeVisible();
    expect(screen.getByRole("link", { name: "Show all in page order" })).toHaveAttribute("href", `/cases/${CASE_ID}/read`);
    expect(await axeViolations(container)).toEqual([]);
  });

  test("an entry's link opens its page with the entry, the matched word ids and the term ids, never the words", async () => {
    mockPiles(pack);
    renderAt(PATH);
    const first = await screen.findByLabelText("Entry on page 11");
    const href = within(first).getByRole("link", { name: "Read page 11" }).getAttribute("href")!;
    const url = new URL(href, "http://x");
    expect(url.pathname).toBe(`/cases/${CASE_ID}/read/11`);
    expect(url.searchParams.get("entry")).toBe(id(1));
    expect(url.searchParams.get("match")).toBe("w1,w2");
    expect(url.searchParams.get("term_id")).toBe(TERM);
    expect(url.searchParams.has("term")).toBe(false);
    expect(href).not.toContain("anaemia"); // the expert's own words stay out of the address bar
  });

  test("a spot-check entry's link carries its entry too, and nothing else", async () => {
    mockPiles(pack, { spot: { drawn: true, answered: false, focus_version: 1, entries: [spotEntry(7)], sample_size: 100, intended_size: 1, drawn_size: 1, answered_count: 0, waiting_words: [], next_cursor: null } });
    renderAt(`${PATH}?group=none`);
    const one = await screen.findByLabelText("Entry on page 47");
    expect(within(one).getByRole("link", { name: "Read page 47" })).toHaveAttribute("href", `/cases/${CASE_ID}/read/47?entry=${id(7)}`);
  });

  test("another group is asked for by its address, and so is the group of pages that could not be read reliably", async () => {
    const { log } = mockPiles(pack);
    renderAt(`${PATH}?group=none`);
    expect(await screen.findByLabelText("Entry on page 15")).toBeVisible();
    expect(log.lists.some((q) => q.includes("pile=none"))).toBe(true);
    expect(screen.getByRole("link", { name: /Could not be read reliably/ })).toHaveAttribute("href", `${PATH}?group=unreadable`);
    expect(screen.getByRole("link", { name: /Read next/ })).toHaveAttribute("href", `${PATH}?group=possible`);
  });

  test("a group row has no 'I've read this': an entry is read on its page, after it was opened", async () => {
    const { log } = mockPiles(pack);
    renderAt(PATH);
    const first = await screen.findByLabelText("Entry on page 11");
    expect(within(first).queryByRole("button", { name: "I've read this page" })).toBeNull();
    expect(within(first).getByText("Not read yet")).toBeVisible();
    expect(screen.queryByRole("button", { name: "I've read this page" })).toBeNull();
    expect(log.reads).toEqual([]);
  });

  test("an entry already read shows as read with no button", async () => {
    mockPiles(pack, { entries: { match: [entry(1, { read: true })] } });
    renderAt(PATH);
    const first = await screen.findByLabelText("Entry on page 11");
    expect(within(first).getByText("You've read this")).toBeVisible();
    expect(within(first).queryByRole("button", { name: "I've read this page" })).toBeNull();
  });

  test.each([
    ["scoring", "We're putting your records in reading order. You can read in page order meanwhile."],
    ["failed", "We couldn't sort your records this time. You can read them in page order."],
    ["idle", "Your records have not been sorted yet. You can read them in page order."],
    ["none", "You haven't confirmed the issues in this case yet, so there is no reading order to show. You can read every page in page order."],
  ] as const)("while the status is %s it says so, lists no entries and offers page order", async (status, words) => {
    mockPiles(pack, { status });
    renderAt(PATH);
    expect(await screen.findByText(words)).toBeVisible();
    expect(screen.queryByLabelText(/^Entry on page/)).toBeNull();
    expect(screen.getByRole("link", { name: "Show all in page order" })).toHaveAttribute("href", `/cases/${CASE_ID}/read`);
  });

  // WRONG-009: a list that cannot be shown always leads to the screen that can start it.
  test.each([
    ["none", "Go to the issues", null],
    ["idle", "Check your issues", "We sort them when we have finished reading your records. If that is done, open your issues and choose \"Confirm issues\"."],
    ["failed", "Check your issues", "To try again, open your issues and choose \"Confirm issues\"."],
  ] as const)("while the status is %s it links to the issues and says what that does", async (status, link, how) => {
    mockPiles(pack, { status });
    const { container } = renderAt(PATH);
    expect(await screen.findByRole("link", { name: link })).toHaveAttribute("href", `/cases/${CASE_ID}/issues`);
    if (how) expect(screen.getByText(how)).toBeVisible();
    expect(screen.queryByText(/every entry is in one of these groups/)).toBeNull(); // there are no groups to see
    expect(await axeViolations(container)).toEqual([]);
  });

  test("while the records are being sorted there is nothing to do on the issues", async () => {
    mockPiles(pack, { status: "scoring" });
    renderAt(PATH);
    await screen.findByText("We're putting your records in reading order. You can read in page order meanwhile.");
    expect(screen.queryByRole("link", { name: /issues/i })).toBeNull();
  });

  test("when the sorting finishes the case stream makes it load again, without asking over and over", async () => {
    const { log, state } = mockPiles(pack, { status: "scoring" });
    renderAt(PATH);
    await screen.findByText("We're putting your records in reading order. You can read in page order meanwhile.");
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

  test("with the flag on but the case's choice off the screen sends the reader to reading page by page", async () => {
    mockPiles(pack);
    server.use(http.get(`${C}/focus-choice`, () => json({ available: true, case_choice: false, account_default: false, on: false, set_by: null, set_at: null })));
    const { router } = renderAt(PATH);
    await waitFor(() => expect(router.state.location.pathname).toBe(`/cases/${CASE_ID}/read`));
  });

  test("entries not sorted yet are a visible group, with a notice, and the other groups still show", async () => {
    mockPiles(pack, {
      status: "partial",
      unsorted: 2,
      entries: { match: [entry(1)], unsorted: [entry(8, { band: "unsorted", matched: [] })] },
    });
    renderAt(PATH);
    expect(await screen.findByText("Some entries have not been sorted yet. They are in \"Not sorted yet\" so none is missed.")).toBeVisible();
    const groups = screen.getByRole("navigation", { name: "Groups of entries" });
    const tab = within(groups).getByRole("link", { name: /Not sorted yet/ });
    expect(tab).toHaveTextContent("2");
    expect(tab).toHaveAttribute("href", `${PATH}?group=unsorted`);
    expect(await screen.findByLabelText("Entry on page 11")).toBeVisible();
  });

  test("the not sorted yet group lists its entries and is not offered when nothing waits", async () => {
    mockPiles(pack, { status: "partial", unsorted: 1, entries: { unsorted: [entry(8, { band: "unsorted", matched: [] })] } });
    const { unmount } = renderAt(`${PATH}?group=unsorted`);
    expect(await screen.findByLabelText("Entry on page 18")).toBeVisible();
    unmount();
    mockPiles(pack);
    renderAt(PATH);
    await screen.findByLabelText("Entry on page 11");
    expect(screen.queryByRole("link", { name: /Not sorted yet/ })).toBeNull();
    expect(screen.queryByText(/have not been sorted yet/)).toBeNull();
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
    const { user, container } = renderAt(`${PATH}?group=none`);
    await user.click(await screen.findByRole("button", { name: "Show me some entries" }));
    expect(log.draws).toBe(1);
    const one = await screen.findByLabelText("Entry on page 47");
    expect(within(one).getByRole("link", { name: "Read page 47" })).toBeVisible();
    await user.click(within(one).getByRole("button", { name: "Doesn't matter" }));
    await waitFor(() => expect(log.answers).toEqual([{ id: id(7), body: { answer: "not_relevant" } }]));
    const two = await screen.findByLabelText("Entry on page 48");
    await user.click(within(two).getByRole("button", { name: "This matters" }));
    expect(await screen.findByText("You've finished checking the entries with no link found. Thank you.")).toBeVisible();
    expect(await axeViolations(container)).toEqual([]);
  });

  test("shows a draw that was already made, with the answers given", async () => {
    mockPiles(launchPack, { spot: { drawn: true, answered: false, focus_version: 1, entries: [spotEntry(7, "not_relevant"), spotEntry(8)], sample_size: 100, intended_size: 2, drawn_size: 2, answered_count: 0, waiting_words: [], next_cursor: null } });
    renderAt(`${PATH}?group=none`);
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

  test("'This matters' offers to add a word, and adding it only keeps the word: nothing is sorted again yet", async () => {
    const { log } = mockPiles(launchPack);
    const { user } = renderAt(`${PATH}?group=none`);
    await user.click(await screen.findByRole("button", { name: "Show me some entries" }));
    await user.click(within(await screen.findByLabelText("Entry on page 47")).getByRole("button", { name: "This matters" }));
    await user.type(await screen.findByLabelText("Word to add"), "ferritin");
    await user.click(screen.getByRole("button", { name: "Add word" }));
    expect(await screen.findByText("Word kept. Your records are not sorted again yet.")).toBeVisible();
    expect(log.adds).toEqual([{ term: "ferritin" }]);
  });

  test("is not offered to someone who may not do it, and the draw they could see is shown without buttons", async () => {
    mockPiles(launchPack, { noSpotCheck: true, spot: { drawn: true, answered: false, focus_version: 1, entries: [spotEntry(7)], sample_size: 100, intended_size: 1, drawn_size: 1, answered_count: 0, waiting_words: [], next_cursor: null } });
    renderAt(`${PATH}?group=none`);
    const one = await screen.findByLabelText("Entry on page 47");
    expect(within(one).queryByRole("button")).toBeNull();
    expect(screen.queryByRole("button", { name: "Show me some entries" })).toBeNull();
  });

  test("is not offered to someone who may not do it when nothing was drawn", async () => {
    mockPiles(launchPack, { noSpotCheck: true });
    renderAt(`${PATH}?group=none`);
    await screen.findByLabelText("Entry on page 15");
    expect(screen.queryByRole("button", { name: "Show me some entries" })).toBeNull();
  });

  test("an entry whose page was not read yet asks for the page to be read first, with no answer buttons", async () => {
    mockPiles(launchPack, { spot: { drawn: true, answered: false, focus_version: 1, entries: [spotEntry(7, null, false), spotEntry(8)], sample_size: 100, intended_size: 2, drawn_size: 2, answered_count: 0, waiting_words: [], next_cursor: null } });
    renderAt(`${PATH}?group=none`);
    const unread = await screen.findByLabelText("Entry on page 47");
    expect(within(unread).getByText("Read the page first, then say if it matters.")).toBeVisible();
    expect(within(unread).queryByRole("button", { name: "This matters" })).toBeNull();
    expect(within(screen.getByLabelText("Entry on page 48")).getByRole("button", { name: "This matters" })).toBeVisible();
  });

  test("the answer buttons wait while an answer is being saved, so one tap sends one answer", async () => {
    let release = () => {};
    const { log } = mockPiles(launchPack, {
      spot: { drawn: true, answered: false, focus_version: 1, entries: [spotEntry(7), spotEntry(8)], sample_size: 100, intended_size: 2, drawn_size: 2, answered_count: 0, waiting_words: [], next_cursor: null },
      holdAnswer: new Promise<void>((resolve) => (release = resolve)),
    });
    const { user } = renderAt(`${PATH}?group=none`);
    const one = await screen.findByLabelText("Entry on page 47");
    await user.click(within(one).getByRole("button", { name: "This matters" }));
    await waitFor(() => expect(log.answers).toHaveLength(1));
    for (const b of screen.getAllByRole("button", { name: /This matters|Doesn't matter/ })) expect(b).toBeDisabled();
    await user.click(within(one).getByRole("button", { name: "Doesn't matter" }));
    expect(log.answers).toHaveLength(1);
    release();
    expect(await within(one).findByText("You said it matters")).toBeVisible();
  });

  test("no form to add a word is shown while adding one is not available", async () => {
    mockPiles(launchPack, { offerWord: false });
    const { user } = renderAt(`${PATH}?group=none`);
    await user.click(await screen.findByRole("button", { name: "Show me some entries" }));
    await user.click(within(await screen.findByLabelText("Entry on page 47")).getByRole("button", { name: "This matters" }));
    expect(await screen.findByText("You said it matters")).toBeVisible();
    expect(screen.queryByLabelText("Word to add")).toBeNull();
    expect(screen.queryByRole("button", { name: "Add word" })).toBeNull();
  });

  test("when adding a word is not available yet it says so and keeps the answer", async () => {
    const { log } = mockPiles(launchPack, { addStatus: 503 });
    const { user } = renderAt(`${PATH}?group=none`);
    await user.click(await screen.findByRole("button", { name: "Show me some entries" }));
    await user.click(within(await screen.findByLabelText("Entry on page 47")).getByRole("button", { name: "This matters" }));
    await user.type(await screen.findByLabelText("Word to add"), "ferritin");
    await user.click(screen.getByRole("button", { name: "Add word" }));
    expect(await screen.findByText("Adding a word isn't available yet.")).toBeVisible();
    expect(log.answers).toHaveLength(1);
  });
});

describe("The group of entries that could not be read reliably", () => {
  const faint = (n: number) => entry(n, { band: "unreadable", matched: [] });

  test("is listed from the server like the others, with a link to the flow for pages we couldn't read beside it", async () => {
    const { log } = mockPiles(launchPack, { entries: { unreadable: [faint(3), faint(4)] } });
    const { container } = renderAt(`${PATH}?group=unreadable`);
    expect(await screen.findByLabelText("Entry on page 13")).toBeVisible();
    expect(screen.getByLabelText("Entry on page 14")).toBeVisible();
    expect(log.lists.some((q) => q.includes("pile=unreadable"))).toBe(true);
    expect(screen.getByRole("link", { name: /Could not be read reliably/ })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("link", { name: "Pages we couldn't read" })).toHaveAttribute("href", `/cases/${CASE_ID}/read/couldnt-read`);
    expect(await axeViolations(container)).toEqual([]);
  });

  test("the flow link is offered with this group only", async () => {
    mockPiles(launchPack);
    renderAt(PATH);
    expect(await screen.findByLabelText("Entry on page 11")).toBeVisible();
    expect(screen.queryByRole("link", { name: "Pages we couldn't read" })).toBeNull();
  });
});

describe("Showing more entries", () => {
  test("a failure shows the error words and keeps what is listed and the button", async () => {
    mockPiles(launchPack);
    let asked = 0;
    server.use(
      http.get(`${C}/entries`, ({ request }) => {
        const query = new URL(request.url).searchParams;
        if (query.has("cursor")) {
          asked += 1;
          return apiError(500, "server_error");
        }
        return json({ status: "ready", focus_version: 1, counts: COUNTS, terms: [], entries: [entry(1)], next_cursor: 1 });
      }),
    );
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: "Show more" }));
    expect(await screen.findByRole("alert")).toBeVisible();
    expect(asked).toBe(1);
    expect(screen.getByLabelText("Entry on page 11")).toBeVisible();
    expect(screen.getByRole("button", { name: "Show more" })).toBeEnabled();
  });
});

test("an entry whose date needs checking says so in its group", async () => {
  mockPiles(launchPack, { entries: { match: [entry(1, { date_basis: "please_check" }), entry(2)] } });
  renderAt(PATH);
  const one = await screen.findByLabelText("Entry on page 11");
  expect(within(one).getByText("Please check this date on the page")).toBeVisible();
  expect(screen.getAllByText("Please check this date on the page")).toHaveLength(1);
});

test("an entry whose date needs checking says so in the spot check", async () => {
  const drawn = { ...spotEntry(7), event_date: "2020-05-06", date_basis: "please_check" };
  mockPiles(launchPack, { spot: { drawn: true, answered: false, focus_version: 1, entries: [drawn, spotEntry(8)], sample_size: 100, intended_size: 2, drawn_size: 2, answered_count: 0, waiting_words: [], next_cursor: null } });
  renderAt(`${PATH}?group=none`);
  const one = await screen.findByLabelText("Entry on page 47");
  expect(within(one).getByText("Please check this date on the page")).toBeVisible();
});

test("an entry with no date says nothing about checking one", async () => {
  mockPiles(launchPack, { entries: { match: [entry(1, { event_date: null, date_basis: "please_check" })] } });
  renderAt(PATH);
  await screen.findByLabelText("Entry on page 11");
  expect(screen.queryByText("Please check this date on the page")).toBeNull();
});
