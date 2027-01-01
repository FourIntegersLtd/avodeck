// Screen 9c, the spot check of a hundred (decision 0048): shown a part at a time, how many are answered, the words the
// expert found kept until the end, and one step that uses them all.
import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import type { Schemas } from "../../foundation/platform-client";
import { launchPack } from "../../test/fixtures";
import { apiError, http, json, server } from "../../test/api";
import { axeViolations, renderAt } from "../../test/render";
import { CASE_ID, EXPERT_ACTIONS, theCase } from "./testData";
import { mockReader } from "./testing";
import "./index";

const C = `/v1/cases/${CASE_ID}`;
const AT = `/cases/${CASE_ID}/read/reading-order?group=check`;
const eid = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
type Answer = "relevant" | "not_relevant" | null;

interface Setup {
  total?: number;
  answers?: Answer[];
  drawn?: boolean;
  waiting?: string[];
  mayAnswer?: boolean;
  fail?: Partial<Record<"draw" | "answer" | "add" | "apply", [number, string]>>;
}

function mock({ total = 45, answers = [], drawn = true, waiting = [], mayAnswer = true, fail = {} }: Setup = {}) {
  mockReader(launchPack, { flags: { focus_filter: true } });
  const now = { drawn, waiting, given: Array.from({ length: total }, (_, i) => answers[i] ?? null) };
  const log = { views: [] as string[], applies: 0, lists: 0, adds: [] as string[] };
  const view = (url: string) => {
    const query = new URL(url).searchParams;
    log.views.push(query.toString());
    const cursor = Number(query.get("cursor") ?? 0);
    const limit = Number(query.get("limit") ?? 100);
    const all = now.given.map((answer, i) => ({ id: eid(i + 1), kind: "note", event_date: null, first_page: i + 1, last_page: i + 1, answer, read: true }));
    const done = now.given.filter((a) => a !== null).length;
    return {
      drawn: now.drawn, answered: now.drawn && done === total, focus_version: 1, entries: now.drawn ? all.slice(cursor, cursor + limit) : [],
      sample_size: 40, intended_size: now.drawn ? total : 0, drawn_size: now.drawn ? total : 0, answered_count: now.drawn ? done : 0, waiting_words: now.waiting,
      next_cursor: now.drawn && cursor + limit < total ? cursor + limit : null,
    };
  };
  const refuse = (step: keyof NonNullable<Setup["fail"]>) => fail[step] && apiError(...fail[step]);
  server.use(
    http.get(C, () => json(theCase({ allowed_actions: [...EXPERT_ACTIONS, ...(mayAnswer ? ["focus.spot_check"] : [])] }))),
    http.get(`${C}/entries`, () => {
      log.lists += 1;
      return json({ status: "ready", focus_version: 1, counts: { to_read: 0, other: total }, entries: [], next_cursor: null });
    }),
    http.get(`${C}/focus/spot-check`, ({ request }) => json(view(request.url))),
    http.post(`${C}/focus/spot-check`, ({ request }) => {
      const no = refuse("draw");
      if (no) return no;
      now.drawn = true;
      return json(view(request.url));
    }),
    http.put(`${C}/focus/spot-check/answers/:id`, async ({ params, request }) => {
      const no = refuse("answer");
      if (no) return no;
      const { answer } = (await request.json()) as { answer: Answer };
      now.given[Number(String(params.id).slice(-12)) - 1] = answer;
      return json({ ...view(request.url), offer_add_word: answer === "relevant" });
    }),
    http.post(`${C}/focus/spot-check/add-word`, async ({ request }) => {
      const { term } = (await request.json()) as Schemas["AddWordIn"];
      log.adds.push(term);
      const no = refuse("add");
      if (no) return no;
      now.waiting = [...now.waiting, term];
      return json({ focus_version: 1, waiting_words: now.waiting });
    }),
    http.post(`${C}/focus/spot-check/apply-words`, () => {
      log.applies += 1;
      const no = refuse("apply");
      if (no) return no;
      now.waiting = [];
      now.drawn = false;
      return json({ focus_version: 2, waiting_words: [] });
    }),
  );
  return log;
}
const on = (page: number) => screen.findByLabelText(`Entry on page ${page}`);
const USE = { name: "Use these words and sort again" };
const allAnswered = (n: number) => Array.from({ length: n }, (): Answer => "not_relevant");

describe("The spot check of a hundred", () => {
  test("says what it is, with the number of entries the server takes, and that it cannot prove nothing was missed", async () => {
    mock({ drawn: false });
    renderAt(AT);
    expect(await screen.findByText(/up to 40 entries, picked at random/)).toBeVisible();
    expect(screen.getByText(/can't prove that nothing was missed/)).toBeVisible();
  });

  test("shows twenty at a time with how many are answered, and the part shown is kept in the address", async () => {
    const log = mock({ answers: ["relevant", "not_relevant"] });
    const { user, router, container } = renderAt(AT);
    await on(1);
    expect(screen.getByText("2 of 45 answered")).toBeVisible();
    expect(screen.getAllByRole("article")).toHaveLength(20);
    expect(screen.queryByRole("link", { name: "Previous entries" })).toBeNull();
    await user.click(screen.getByRole("link", { name: "Next entries" }));
    await on(21);
    expect(screen.queryByLabelText("Entry on page 1")).toBeNull();
    expect(router.state.location.search).toBe("?group=check&from=20");
    expect(log.views.at(-1)).toBe("cursor=20&limit=20");
    await user.click(screen.getByRole("link", { name: "Next entries" }));
    await on(45);
    expect(screen.queryByRole("link", { name: "Next entries" })).toBeNull();
    await user.click(screen.getByRole("link", { name: "Previous entries" }));
    await on(21);
    expect(await axeViolations(container)).toEqual([]);
  });

  test("coming back to a part of the check opens that part, and an answer there keeps it", async () => {
    const log = mock();
    const { user } = renderAt(`${AT}&from=20`);
    await user.click(within(await on(21)).getByRole("button", { name: "Doesn't matter" }));
    expect(await screen.findByText("1 of 45 answered")).toBeVisible();
    expect(await on(21)).toBeVisible();
    expect(log.views).toEqual(["cursor=20&limit=20", "cursor=20&limit=20"]);
  });

  // ROUGH-020: a word found here names no issue, so it goes on all of them.
  test("says that a word found here is ticked on every issue, where it is typed and where it is used", async () => {
    mock({ answers: allAnswered(45), waiting: ["pallor"] });
    renderAt(AT);
    await on(1);
    expect(screen.getByText("These words will be ticked on every issue you have kept in this case.")).toBeVisible();
    expect(screen.getByText("Is there a word we should look for? When you use it, we tick it on every issue you have kept. To look for it on one issue only, add it to that issue instead. We keep it here until the check is done.")).toBeVisible();
  });

  test("an address with no such part opens the first", async () => {
    mock();
    renderAt(`${AT}&from=lots`);
    expect(await on(1)).toBeVisible();
  });

  test("words are kept, not used, until every entry has an answer; then one step uses them all and loads again", async () => {
    const log = mock({ total: 2 });
    const { user } = renderAt(AT);
    await user.click(within(await on(1)).getByRole("button", { name: "This matters" }));
    await user.type(await screen.findByLabelText("Word to add"), "ferritin");
    await user.click(screen.getByRole("button", { name: "Add word" }));
    const kept = await screen.findByRole("list", { name: "Words you found" });
    expect(within(kept).getByText("ferritin")).toBeVisible();
    expect(screen.queryByRole("button", USE)).toBeNull();
    expect(screen.getByText("When every entry has an answer, you can use these words to sort your records again.")).toBeVisible();
    await user.type(screen.getByLabelText("Word to add"), "pallor");
    await user.click(screen.getByRole("button", { name: "Add word" }));
    await within(kept).findByText("pallor");
    expect(log.applies).toBe(0);
    await user.click(within(await on(2)).getByRole("button", { name: "Doesn't matter" }));
    const before = log.lists;
    await user.click(await screen.findByRole("button", USE));
    expect(await screen.findByText("We're sorting your records again with your words.")).toBeVisible();
    expect(log.applies).toBe(1);
    await waitFor(() => expect(log.lists).toBeGreaterThan(before));
    await waitFor(() => expect(screen.queryByRole("list", { name: "Words you found" })).toBeNull());
  });

  test("words waiting from an earlier visit are shown, with the one step when the check is finished", async () => {
    mock({ total: 2, answers: allAnswered(2), waiting: ["ferritin"] });
    renderAt(AT);
    expect(await screen.findByRole("button", USE)).toBeEnabled();
    expect(within(screen.getByRole("list", { name: "Words you found" })).getByText("ferritin")).toBeVisible();
    expect(screen.getByLabelText("Word to add")).toHaveAttribute("maxlength", "60"); // what the server takes
  });

  test("a word the server refuses says how long it may be", async () => {
    mock({ total: 2, answers: allAnswered(2), waiting: ["ferritin"], fail: { add: [422, "invalid"] } });
    const { user } = renderAt(AT);
    await user.type(await screen.findByLabelText("Word to add"), "pallor");
    await user.click(screen.getByRole("button", { name: "Add word" }));
    expect(await screen.findByText("We couldn't keep that. Please type one word or a short phrase of 60 characters or fewer.")).toBeVisible();
  });

  test("with no words found there is nothing to use", async () => {
    mock({ total: 2, answers: allAnswered(2) });
    renderAt(AT);
    expect(await screen.findByText("You've finished checking the entries with no link found. Thank you.")).toBeVisible();
    expect(screen.queryByRole("button", USE)).toBeNull();
  });

  test("someone who may not do the check sees the words but cannot add or use them", async () => {
    mock({ total: 2, answers: allAnswered(2), waiting: ["ferritin"], mayAnswer: false });
    renderAt(AT);
    expect(await screen.findByText("ferritin")).toBeVisible();
    expect(screen.queryByRole("button", USE)).toBeNull();
    expect(screen.queryByLabelText("Word to add")).toBeNull();
  });
});

describe("When the server refuses a step it says why in plain words", () => {
  const CHANGED = "Something changed while you were working, so nothing was saved. This is the latest. Please try again.";

  test("the records are not in order yet", async () => {
    mock({ drawn: false, fail: { draw: [409, "not_ready"] } });
    const { user } = renderAt(AT);
    await user.click(await screen.findByRole("button", { name: "Show me some entries" }));
    expect(await screen.findByText("Your records are still being put in order. You can do this check when that has finished.")).toBeVisible();
  });

  test.each([
    ["not_read", "Read the page first, then say if it matters."],
    ["conflict", CHANGED],
  ])("an answer: %s", async (code, words) => {
    mock({ fail: { answer: [409, code] } });
    const { user } = renderAt(AT);
    await user.click(within(await on(1)).getByRole("button", { name: "This matters" }));
    expect(await screen.findByText(words)).toBeVisible();
  });

  test.each([
    [409, "not_finished", "Some entries in the check still need an answer. Answer them all, then use your words."],
    [409, "no_words", "There are no words waiting to be used."],
    [409, "conflict", CHANGED],
    [503, "not_available", "Sorting again with your words isn't available at the moment. Your words are kept. Please try again later."],
  ])("using the words: %s %s", async (status, code, words) => {
    mock({ total: 1, answers: allAnswered(1), waiting: ["ferritin"], fail: { apply: [status, code] } });
    const { user } = renderAt(AT);
    await user.click(await screen.findByRole("button", USE));
    expect(await screen.findByText(words)).toBeVisible();
  });

  test("with no issue to sort by, using the words says to add one first and leads there; the words are kept", async () => {
    mock({ total: 1, answers: allAnswered(1), waiting: ["ferritin"], fail: { apply: [409, "no_issues"] } });
    const { user } = renderAt(AT);
    await user.click(await screen.findByRole("button", USE));
    expect(await screen.findByText("There is no issue to sort your records by, so your words were not used. They are kept. Add an issue first, then come back and use them.")).toBeVisible();
    expect(screen.getByRole("link", { name: "Add an issue" })).toHaveAttribute("href", `/cases/${CASE_ID}/issues`);
    expect(screen.getByText("ferritin")).toBeVisible();
  });

  test.each([
    [409, "conflict", CHANGED],
    [422, "invalid", "We couldn't keep that. Please type one word or a short phrase of 60 characters or fewer."],
    [503, "not_available", "Adding a word isn't available yet."],
  ])("adding a word: %s %s, and the word typed stays", async (status, code, words) => {
    const log = mock({ total: 2, waiting: ["ferritin"], fail: { add: [status, code] } });
    const { user } = renderAt(AT);
    await user.type(await screen.findByLabelText("Word to add"), "pallor");
    await user.click(screen.getByRole("button", { name: "Add word" }));
    expect(await screen.findByText(words)).toBeVisible();
    expect(screen.getByLabelText("Word to add")).toHaveValue("pallor");
    expect(log.adds).toEqual(["pallor"]);
  });
});
