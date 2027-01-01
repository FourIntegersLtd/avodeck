// Screen 9c, audit row R10-13: using the words of the check also confirms the issues as they stand. When something waits
// there the screen shows it first, and what was shown is sent with the words, so the server can refuse anything else.
import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import type { Schemas } from "../../foundation/platform-client";
import { fixturePack, launchPack } from "../../test/fixtures";
import { apiError, http, json, server } from "../../test/api";
import { axeViolations, renderAt } from "../../test/render";
import { CASE_ID, EXPERT_ACTIONS, theCase } from "./testData";
import { focusNow, mockReader } from "./testing";
import "./index";

const C = `/v1/cases/${CASE_ID}`;
const AT = `/cases/${CASE_ID}/read/reading-order?group=check`;
const USE = { name: "Use these words and sort again" };
const WAITS = /^Something has changed since you last confirmed your issues\. Using these words also confirms them, as they are here\./;
const term = (word: string, ticked: boolean) => ({ id: word, term: word, origin: "pack", status: ticked ? "accepted" : "suggested", topic_key: null, ticked, strength: "moderate", auto: false, enabled_by_expert: ticked, version: 1 });
const issue = (n: number, over: Partial<Schemas["FocusIssueOut"]> = {}): Schemas["FocusIssueOut"] => ({
  id: String(n), number: n, text_verbatim: `Issue text ${n}`, confirmed_text: null, origin: "letter", status: "suggested", version: 1, page: 1, topic_covered: true, terms: [], ...over,
});
const WAITING = {
  fingerprint: "b".repeat(64), pending_changes: true, unticked_for_you: 2, index_date: "2021-05-04", period: { start: "2020-05-04", end: "2021-06-04" },
  issues: [issue(1, { confirmed_text: "My own wording", terms: [term("tiredness", true), term("pallor", false)] }), issue(2), issue(3, { status: "removed" })],
};

function mock(focus: Partial<Schemas["FocusOut"]>, pack = launchPack) {
  mockReader(pack, { flags: { focus_filter: true } });
  const now = { focus: focusNow(focus), sent: [] as unknown[], lists: 0, unticked: focus.unticked_for_you ?? 0, applied: false, refuse: null as string | null, focusStatus: 200 };
  const entry = { id: "e1", kind: "note", event_date: null, first_page: 1, last_page: 1, answer: "relevant", read: true };
  server.use(
    http.get(C, () => json(theCase({ allowed_actions: [...EXPERT_ACTIONS, "focus.spot_check"] }))),
    http.get(`${C}/entries`, () => {
      now.lists += 1;
      return json({ status: "ready", focus_version: 1, counts: { to_read: 0, other: 1 }, entries: [], next_cursor: null, ...(now.unticked ? { unticked_for_you: now.unticked } : {}) });
    }),
    http.get(`${C}/focus`, () => (now.focusStatus === 200 ? json(now.focus) : apiError(now.focusStatus, "server_error"))),
    http.get(`${C}/focus/spot-check`, () =>
      json(
        now.applied
          ? { drawn: false, answered: false, focus_version: 2, entries: [], sample_size: 100 }
          : { drawn: true, answered: true, focus_version: 1, entries: [entry], sample_size: 100, intended_size: 1, drawn_size: 1, answered_count: 1, waiting_words: ["ferritin"], next_cursor: null },
      ),
    ),
    http.post(`${C}/focus/spot-check/apply-words`, async ({ request }) => {
      now.sent.push(await request.json());
      if (now.refuse) return apiError(409, now.refuse);
      now.applied = true;
      now.unticked = 0;
      return json({ focus_version: 2, waiting_words: [] });
    }),
  );
  return now;
}

describe.each([
  { name: "launch packs", pack: launchPack },
  { name: "fixture packs", pack: fixturePack },
])("Using the words while the issues wait to be confirmed, under the $name", ({ pack }) => {
  test("shows the issues, their ticked words and the dates it would confirm, with the way to them", async () => {
    mock(WAITING, pack);
    const { container } = renderAt(AT);
    const use = await screen.findByRole("button", USE);
    const text = screen.getByText(WAITS);
    expect(text.compareDocumentPosition(use) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy(); // seen before the button
    const list = within(screen.getByRole("list", { name: "What will be confirmed" }));
    expect(list.getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "Issue 1: My own wordingWords used: tiredness",
      "Issue 2: Issue text 2No words are ticked for this issue",
      "Issue 3: Issue text 3Taken out",
      expect.stringMatching(/^Date of the event: .*2021/),
      expect.stringMatching(/^Dates you will read in full: .*2020 to .*2021/),
      "2 words we unticked for you will not be used",
    ]);
    expect(within(screen.getByRole("region", { name: "Check the entries with no link found" })).getByRole("link", { name: "Check your issues" })).toHaveAttribute("href", `/cases/${CASE_ID}/issues`);
    expect(await axeViolations(container)).toEqual([]);
  });
});

describe("Using the words", () => {
  test("a word two topics share is listed once", async () => {
    mock({ ...WAITING, issues: [issue(1, { terms: [term("tiredness", true), { ...term("Tiredness", true), id: "two" }, term("pallor", true)] })] });
    renderAt(AT);
    expect(await screen.findByText("Words used: tiredness, pallor")).toBeVisible();
  });

  test("says there is no date of the event when it was cleared, as the words would confirm that too", async () => {
    mock({ ...WAITING, index_date: null });
    renderAt(AT);
    const list = within(await screen.findByRole("list", { name: "What will be confirmed" }));
    expect(list.getByText("No date of the event")).toBeVisible();
    expect(list.queryByText(/^Date of the event:/)).toBeNull();
  });

  test("sends what was shown, and afterwards the notice about unticked words is gone", async () => {
    const now = mock(WAITING);
    const { user } = renderAt(AT);
    expect(await screen.findByText(/^We unticked 2 words/)).toBeVisible();
    await user.click(await screen.findByRole("button", USE));
    expect(await screen.findByText("We're sorting your records again with your words.")).toBeVisible();
    expect(now.sent).toEqual([{ seen: "b".repeat(64) }]);
    await waitFor(() => expect(screen.queryByText(/^We unticked 2 words/)).toBeNull());
    expect(screen.queryByText(WAITS)).toBeNull();
  });

  test("with nothing waiting there is only the button, and what was shown is still sent", async () => {
    const now = mock({});
    const { user } = renderAt(AT);
    await user.click(await screen.findByRole("button", USE));
    await waitFor(() => expect(now.sent).toEqual([{ seen: "a".repeat(64) }]));
    expect(screen.queryByText(WAITS)).toBeNull();
  });

  test.each([[{ packs_updated: true }], [{ unticked_for_you: 1 }]])("%o alone is shown before the words are used", async (over) => {
    mock(over);
    renderAt(AT);
    expect(await screen.findByText(WAITS)).toBeVisible();
  });

  test("when the issues changed meanwhile nothing is used, the latest is shown, and a second try sends that", async () => {
    const now = mock({});
    const { user } = renderAt(AT);
    const use = await screen.findByRole("button", USE);
    now.focus = focusNow(WAITING);
    now.refuse = "focus_changed";
    await user.click(use);
    expect(await screen.findByText("Your issues changed while you were on this page, so your words were not used. This is the latest. Check it, then try again.")).toBeVisible();
    expect(await screen.findByText("Issue 1: My own wording")).toBeVisible();
    now.refuse = null;
    await user.click(screen.getByRole("button", USE));
    await waitFor(() => expect(now.sent).toEqual([{ seen: "a".repeat(64) }, { seen: "b".repeat(64) }]));
  });

  test("when the issues cannot be loaded there is no button to press blind, only a way to try again", async () => {
    const now = mock({});
    now.focusStatus = 500;
    const { user } = renderAt(AT);
    const retry = await screen.findByRole("button", { name: "Try again" });
    expect(screen.queryByRole("button", USE)).toBeNull();
    now.focusStatus = 200;
    await user.click(retry);
    expect(await screen.findByRole("button", USE)).toBeVisible();
  });
});
