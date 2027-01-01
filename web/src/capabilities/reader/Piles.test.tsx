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
const entry = (n: number, over: Partial<Entry> = {}): Entry =>
  ({ id: id(n), first_page: 10 + n, section_position: n, list: "other", sort_order: 3, read: false, ...over }) as Entry;
/** An entry whose page has been read: it says what it is and why. */
const readEntry = (n: number, over: Partial<Entry> = {}) =>
  entry(n, { read: true, kind: "consultation", event_date: "2021-03-03", matched: [{ term_id: TERM, term: "anaemia", page_no: 10 + n, word_ids: ["w1", "w2"] }], ...over });

const COUNTS = { to_read: 2, other: 6 };

interface Piles {
  status: Schemas["PileList"]["status"];
  entries: Record<string, Entry[]>;
  spot: Schemas["FocusSpotCheckOut"];
  addStatus?: number;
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
    entries: { to_read: [readEntry(1), readEntry(2)], other: [entry(5)] },
    spot: NO_SPOT,
    ...state,
  };
  const log: Log = { lists: [], reads: [], draws: 0, answers: [], adds: [] };
  server.use(
    http.get(C, () => json(theCase({ allowed_actions: [...EXPERT_ACTIONS, ...(now.noSpotCheck ? [] : ["focus.spot_check"])] }))),
    http.get(`${C}/entries`, ({ request }) => {
      const query = new URL(request.url).searchParams;
      log.lists.push(query.toString());
      const list = query.get("list") ?? "to_read";
      return json({
        status: now.status,
        focus_version: 1,
        counts: COUNTS,
        entries: now.status === "ready" || now.status === "partial" ? (now.entries[list] ?? []) : [],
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
  test("shows the two lists with their counts and the entries of the first, naming the words that matched", async () => {
    mockPiles(pack);
    const { container } = renderAt(PATH);
    expect(await screen.findByRole("heading", { level: 1, name: "Your reading order" })).toBeVisible();
    const groups = screen.getByRole("navigation", { name: "Groups of entries" });
    expect(within(groups).getByRole("link", { name: /To read/ })).toHaveTextContent("2");
    expect(within(groups).getByRole("link", { name: /Other pages/ })).toHaveTextContent("6");
    expect(within(groups).getByRole("link", { name: /To read/ })).toHaveAttribute("aria-current", "page");
    const first = await screen.findByLabelText("Entry on page 11");
    expect(within(first).getAllByText("anaemia")[0]).toBeVisible();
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
    renderAt(`${PATH}?group=check`);
    const one = await screen.findByLabelText("Entry on page 47");
    expect(within(one).getByRole("link", { name: "Read page 47" })).toHaveAttribute("href", `/cases/${CASE_ID}/read/47?entry=${id(7)}`);
  });

  test("the other list is asked for by its address", async () => {
    const { log } = mockPiles(pack);
    renderAt(`${PATH}?group=other`);
    expect(await screen.findByLabelText("Entry on page 15")).toBeVisible();
    expect(log.lists.some((q) => q.includes("list=other"))).toBe(true);
    expect(screen.getByRole("link", { name: /To read/ })).toHaveAttribute("href", `${PATH}?group=to_read`);
  });

  test("a group row has no 'I've read this': an entry is read on its page, after it was opened", async () => {
    const { log } = mockPiles(pack, { entries: { to_read: [entry(1, { list: "to_read", sort_order: 1 })] } });
    renderAt(PATH);
    const first = await screen.findByLabelText("Entry on page 11");
    expect(within(first).queryByRole("button", { name: "I've read this page" })).toBeNull();
    expect(within(first).getByText("Not read yet")).toBeVisible();
    expect(screen.queryByRole("button", { name: "I've read this page" })).toBeNull();
    expect(log.reads).toEqual([]);
  });

  test("an entry already read shows as read with no button", async () => {
    mockPiles(pack, { entries: { to_read: [readEntry(1)] } });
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
    expect(screen.queryByText(/Nothing is hidden/)).toBeNull(); // there are no groups to see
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

  test("entries not sorted yet are listed with the rest, with a notice", async () => {
    mockPiles(pack, { status: "partial" });
    renderAt(PATH);
    expect(await screen.findByText("Some entries have not been sorted yet. They are listed with the rest, so none is missed.")).toBeVisible();
    expect(await screen.findByLabelText("Entry on page 11")).toBeVisible();
  });

  test("an empty group says so", async () => {
    mockPiles(pack, { entries: { to_read: [] } });
    renderAt(PATH);
    expect(await screen.findByText("Nothing in this group.")).toBeVisible();
  });
});

describe("The spot check of the entries with no link found", () => {
  test("is offered there, draws some entries, takes an answer for each and says when it is done", async () => {
    const { log } = mockPiles(launchPack);
    const { user, container } = renderAt(`${PATH}?group=check`);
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
    renderAt(`${PATH}?group=check`);
    const one = await screen.findByLabelText("Entry on page 47");
    expect(within(one).getByText("You said it doesn't matter")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Show me some entries" })).toBeNull();
  });

  test("is not shown beside the lists", async () => {
    mockPiles(launchPack);
    renderAt(PATH);
    await screen.findByLabelText("Entry on page 11");
    expect(screen.queryByRole("button", { name: "Show me some entries" })).toBeNull();
  });

  test("'This matters' offers to add a word, and adding it only keeps the word: nothing is sorted again yet", async () => {
    const { log } = mockPiles(launchPack);
    const { user } = renderAt(`${PATH}?group=check`);
    await user.click(await screen.findByRole("button", { name: "Show me some entries" }));
    await user.click(within(await screen.findByLabelText("Entry on page 47")).getByRole("button", { name: "This matters" }));
    await user.type(await screen.findByLabelText("Word to add"), "ferritin");
    await user.click(screen.getByRole("button", { name: "Add word" }));
    expect(await screen.findByText("Word kept. Your records are not sorted again yet.")).toBeVisible();
    expect(log.adds).toEqual([{ term: "ferritin" }]);
  });

  test("is not offered to someone who may not do it, and the draw they could see is shown without buttons", async () => {
    mockPiles(launchPack, { noSpotCheck: true, spot: { drawn: true, answered: false, focus_version: 1, entries: [spotEntry(7)], sample_size: 100, intended_size: 1, drawn_size: 1, answered_count: 0, waiting_words: [], next_cursor: null } });
    renderAt(`${PATH}?group=check`);
    const one = await screen.findByLabelText("Entry on page 47");
    expect(within(one).queryByRole("button")).toBeNull();
    expect(screen.queryByRole("button", { name: "Show me some entries" })).toBeNull();
  });

  test("is not offered to someone who may not do it when nothing was drawn", async () => {
    mockPiles(launchPack, { noSpotCheck: true });
    renderAt(`${PATH}?group=check`);
    await screen.findByRole("heading", { name: "Check the entries with no link found" });
    expect(screen.queryByRole("button", { name: "Show me some entries" })).toBeNull();
  });

  test("an entry whose page was not read yet asks for the page to be read first, with no answer buttons", async () => {
    mockPiles(launchPack, { spot: { drawn: true, answered: false, focus_version: 1, entries: [spotEntry(7, null, false), spotEntry(8)], sample_size: 100, intended_size: 2, drawn_size: 2, answered_count: 0, waiting_words: [], next_cursor: null } });
    renderAt(`${PATH}?group=check`);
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
    const { user } = renderAt(`${PATH}?group=check`);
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
    const { user } = renderAt(`${PATH}?group=check`);
    await user.click(await screen.findByRole("button", { name: "Show me some entries" }));
    await user.click(within(await screen.findByLabelText("Entry on page 47")).getByRole("button", { name: "This matters" }));
    expect(await screen.findByText("You said it matters")).toBeVisible();
    expect(screen.queryByLabelText("Word to add")).toBeNull();
    expect(screen.queryByRole("button", { name: "Add word" })).toBeNull();
  });

  test("when adding a word is not available yet it says so and keeps the answer", async () => {
    const { log } = mockPiles(launchPack, { addStatus: 503 });
    const { user } = renderAt(`${PATH}?group=check`);
    await user.click(await screen.findByRole("button", { name: "Show me some entries" }));
    await user.click(within(await screen.findByLabelText("Entry on page 47")).getByRole("button", { name: "This matters" }));
    await user.type(await screen.findByLabelText("Word to add"), "ferritin");
    await user.click(screen.getByRole("button", { name: "Add word" }));
    expect(await screen.findByText("Adding a word isn't available yet.")).toBeVisible();
    expect(log.answers).toHaveLength(1);
  });
});

describe("The flow for pages we couldn't read", () => {
  test("is linked beside the pages to read, and only there", async () => {
    mockPiles(launchPack);
    const { unmount, container } = renderAt(PATH);
    expect(await screen.findByRole("link", { name: "Pages we couldn't read" })).toHaveAttribute("href", `/cases/${CASE_ID}/read/couldnt-read`);
    expect(await axeViolations(container)).toEqual([]);
    unmount();
    mockPiles(launchPack);
    renderAt(`${PATH}?group=other`);
    await screen.findByLabelText("Entry on page 15");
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
        return json({ status: "ready", focus_version: 1, counts: COUNTS, entries: [entry(1)], next_cursor: 1 });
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
  mockPiles(launchPack, { entries: { to_read: [readEntry(1, { date_basis: "please_check" }), readEntry(2)] } });
  renderAt(PATH);
  const one = await screen.findByLabelText("Entry on page 11");
  expect(within(one).getByText("Please check this date on the page")).toBeVisible();
  expect(screen.getAllByText("Please check this date on the page")).toHaveLength(1);
});

test("an entry whose date needs checking says so in the spot check", async () => {
  const drawn = { ...spotEntry(7), event_date: "2020-05-06", date_basis: "please_check" };
  mockPiles(launchPack, { spot: { drawn: true, answered: false, focus_version: 1, entries: [drawn, spotEntry(8)], sample_size: 100, intended_size: 2, drawn_size: 2, answered_count: 0, waiting_words: [], next_cursor: null } });
  renderAt(`${PATH}?group=check`);
  const one = await screen.findByLabelText("Entry on page 47");
  expect(within(one).getByText("Please check this date on the page")).toBeVisible();
});

test("an entry with no date says nothing about checking one", async () => {
  mockPiles(launchPack, { entries: { to_read: [readEntry(1, { event_date: null, date_basis: "please_check" })] } });
  renderAt(PATH);
  await screen.findByLabelText("Entry on page 11");
  expect(screen.queryByText("Please check this date on the page")).toBeNull();
});
