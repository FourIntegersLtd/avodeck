// S06b Issues in this case (decision 0039, flag `focus_filter`): the letter's own words for each issue, the
// related words we will look for (tick to keep), the expert's own issues and words, and one "Confirm issues".
// The words come from the server; the browser only shows them and sends what the expert did.
import { delay } from "msw";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";
import { apiError, http, HttpResponse, json, server } from "../../test/api";
import { CASE_A } from "../../test/fixtures";
import { axeViolations, renderAt } from "../../test/render";
import { flagsOn, focus, focusIssue, focusTerm, inCase, launchWords, nowFocus, nowFocusChoice, questions, type PackRun } from "./testing";

function shown(run: PackRun, over: Parameters<typeof focus>[0] = {}, flags: string[] = ["focus_filter"]) {
  inCase(run);
  flagsOn(...flags);
  const body = focus(over);
  server.use(http.get("/v1/cases/:caseId/focus", () => json(body)));
  return body;
}

const PATH = `/cases/${CASE_A}/issues`;
const NO_WORDS = focusIssue({ id: "f2222222-2222-4222-8222-222222222222", number: 2, text_verbatim: "Whether a referral should have been made, and if so when.", page: 3, terms: [], topic_covered: false });

const SAVED = "Saved. Your issues, ticked words and dates are confirmed.";
const CHANGED_FIRST = "Something changed while you were here. We've shown the latest. Please check it before you confirm.";

/** A server that takes the days, the date of the event and the confirm, keeps them, and lists what it was sent. */
function confirmable(): unknown[] {
  const sent: unknown[] = [];
  const now: Parameters<typeof nowFocus>[0] = {};
  server.use(
    http.put("/v1/cases/:caseId/focus/period", async ({ request }) => {
      const body = (await request.json()) as { start: string; end: string };
      sent.push(body);
      nowFocus(Object.assign(now, { period: body }));
      return json(body);
    }),
    http.put("/v1/cases/:caseId/focus/index-date", async ({ request }) => {
      const body = (await request.json()) as { index_date: string | null };
      sent.push(body);
      nowFocus(Object.assign(now, { index_date: body.index_date }));
      return json(body);
    }),
    http.post("/v1/cases/:caseId/focus/confirm", () => {
      sent.push("confirm");
      nowFocus(Object.assign(now, { issues: [focusIssue({ status: "confirmed" })], version: 1 }));
      return json({ version: 1, issues: 1, words: 2, changed: true, scoring_queued: true });
    }),
  );
  return sent;
}

describe.each<PackRun>(["launch", "fixture"])("under the %s packs", (run) => {
  test("shows each issue in the letter's own words with its words to look for, and passes axe", async () => {
    shown(run);
    const { container } = renderAt(PATH);
    expect(await screen.findByRole("heading", { level: 1, name: "Issues and the dates you will read in full" })).toBeInTheDocument();
    const card = await screen.findByRole("article", { name: "Issue 1" });
    expect(within(card).getByText(focusIssue().text_verbatim)).toBeInTheDocument();
    expect(within(card).getByText("From page 2 of the letter")).toBeInTheDocument();
    expect(within(card).getByRole("checkbox", { name: "anaemia" })).toBeChecked();
    expect(within(card).getByRole("checkbox", { name: "haemorrhoids" })).not.toBeChecked();
    expect(screen.getByText("1 issue · 2 words ticked")).toBeInTheDocument();
    if (run === "fixture") expect(document.body.textContent).not.toMatch(launchWords());
    expect(await axeViolations(container)).toEqual([]);
  });
});

test("unticking a word sends the version of that word you saw", async () => {
  shown("launch");
  let sent: { body: unknown; ifMatch: string | null; id: string } | undefined;
  server.use(
    http.patch("/v1/cases/:caseId/focus/terms/:id", async ({ request, params }) => {
      sent = { body: await request.json(), ifMatch: request.headers.get("if-match"), id: String(params.id) };
      nowFocus({ issues: [focusIssue({ terms: [focusTerm({ ticked: false, status: "removed", version: 2 }), focusTerm({ id: "e2222222-2222-4222-8222-222222222222", term: "ferritin" })] })] });
      return HttpResponse.json(focusTerm({ ticked: false, status: "removed", version: 2 }), { headers: { etag: '"2"' } });
    }),
  );
  const { user } = renderAt(PATH);
  const card = await screen.findByRole("article", { name: "Issue 1" });
  await user.click(within(card).getByRole("checkbox", { name: "anaemia" }));
  await waitFor(() => expect(sent).toEqual({ body: { ticked: false }, ifMatch: '"1"', id: focusTerm().id }));
  await waitFor(() => expect(screen.getByText("1 issue · 1 word ticked")).toBeInTheDocument());
});

test("an issue with no ready words says so, and the expert can add a word of their own", async () => {
  shown("launch", { issues: [NO_WORDS] });
  let sent: unknown;
  server.use(
    http.post("/v1/cases/:caseId/focus/issues/:id/terms", async ({ request }) => {
      sent = await request.json();
      nowFocus({ issues: [{ ...NO_WORDS, terms: [focusTerm({ term: "colonoscopy", origin: "expert", status: "accepted" })] }] });
      return HttpResponse.json(focusTerm({ term: "colonoscopy", origin: "expert", status: "accepted" }), { status: 201, headers: { etag: '"1"' } });
    }),
  );
  const { user } = renderAt(PATH);
  const card = await screen.findByRole("article", { name: "Issue 2" });
  expect(within(card).getByText("We have no ready list of words for this one.")).toBeInTheDocument();
  expect(within(card).queryByRole("button", { name: "Suggest related words" })).not.toBeInTheDocument(); // the flag is off
  await user.click(within(card).getByRole("button", { name: "Add your own word" }));
  await user.type(within(card).getByLabelText("Your word"), "colonoscopy");
  await user.click(within(card).getByRole("button", { name: "Add this word" }));
  await waitFor(() => expect(sent).toEqual({ term: "colonoscopy" }));
  expect(await within(card).findByRole("checkbox", { name: "colonoscopy" })).toBeChecked();
});

// ROUGH-020
test("a word that is too long is refused in plain words, with the longest the server takes", async () => {
  shown("launch", { issues: [NO_WORDS] });
  server.use(http.post("/v1/cases/:caseId/focus/issues/:id/terms", () => apiError(422, "word_too_long", { longest: 60 })));
  const { user } = renderAt(PATH);
  const card = await screen.findByRole("article", { name: "Issue 2" });
  await user.click(within(card).getByRole("button", { name: "Add your own word" }));
  await user.click(within(card).getByLabelText("Your word"));
  await user.paste("x".repeat(400));
  await user.click(within(card).getByRole("button", { name: "Add this word" }));
  expect(await within(card).findByText("That is too long. Please keep the word or short phrase to 60 characters or fewer.")).toBeInTheDocument();
});

test("the message about the days goes as soon as a day is changed", async () => {
  shown("launch");
  server.use(http.put("/v1/cases/:caseId/focus/period", () => apiError(422, "invalid")));
  const { user } = renderAt(PATH);
  const last = await screen.findByLabelText("Last day");
  fireEvent.change(last, { target: { value: "2023-12-31" } });
  await user.click(screen.getByRole("button", { name: "Confirm issues" }));
  expect(await screen.findByText("The last day is before the first day. Please check both days.")).toBeInTheDocument();
  fireEvent.change(last, { target: { value: "2024-06-30" } });
  expect(screen.queryByText("The last day is before the first day. Please check both days.")).toBeNull();
});

test("the box for an issue of your own takes the cursor and is brought into view", async () => {
  shown("launch");
  const into = vi.fn();
  Element.prototype.scrollIntoView = into;
  const { user } = renderAt(PATH);
  await user.click(await screen.findByRole("button", { name: "Add an issue of your own" }));
  expect(screen.getByLabelText("The issue, in your words")).toHaveFocus();
  expect(into).toHaveBeenCalled();
});

test("a word that is already there shows a plain message", async () => {
  shown("launch", { issues: [NO_WORDS] });
  server.use(http.post("/v1/cases/:caseId/focus/issues/:id/terms", () => apiError(409, "conflict")));
  const { user } = renderAt(PATH);
  const card = await screen.findByRole("article", { name: "Issue 2" });
  await user.click(within(card).getByRole("button", { name: "Add your own word" }));
  await user.type(within(card).getByLabelText("Your word"), "colonoscopy");
  await user.click(within(card).getByRole("button", { name: "Add this word" }));
  expect(await within(card).findByRole("alert")).toBeInTheDocument();
});

test("suggesting words sends only the issue, and shows the words as not yet ticked", async () => {
  shown("launch", { issues: [NO_WORDS], ai_terms_available: true }, ["focus_filter", "focus_ai_terms"]);
  let sent: unknown;
  server.use(
    http.post("/v1/cases/:caseId/focus/suggest-terms", async ({ request }) => {
      sent = await request.json();
      const issue = { ...NO_WORDS, terms: [focusTerm({ term: "bowel symptoms", origin: "ai", ticked: false, topic_key: null })] };
      nowFocus({ issues: [issue], ai_terms_available: true });
      return json({ unavailable: false, issue });
    }),
  );
  const { user } = renderAt(PATH);
  const card = await screen.findByRole("article", { name: "Issue 2" });
  await user.click(within(card).getByRole("button", { name: "Suggest related words" }));
  await waitFor(() => expect(sent).toEqual({ issue_id: NO_WORDS.id }));
  expect(await within(card).findByRole("checkbox", { name: "bowel symptoms" })).not.toBeChecked();
});

test("when the suggestion could not be made, the expert is told and can still add their own", async () => {
  shown("launch", { issues: [NO_WORDS], ai_terms_available: true }, ["focus_filter", "focus_ai_terms"]);
  server.use(http.post("/v1/cases/:caseId/focus/suggest-terms", () => json({ unavailable: true, issue: NO_WORDS })));
  const { user } = renderAt(PATH);
  const card = await screen.findByRole("article", { name: "Issue 2" });
  await user.click(within(card).getByRole("button", { name: "Suggest related words" }));
  expect(await within(card).findByText("We couldn't suggest words just now. You can add your own.")).toBeInTheDocument();
  expect(within(card).getByRole("button", { name: "Add your own word" })).toBeInTheDocument();
});

test("the expert can add an issue of their own", async () => {
  shown("launch");
  let sent: unknown;
  server.use(
    http.post("/v1/cases/:caseId/focus/issues", async ({ request }) => {
      sent = await request.json();
      nowFocus({ issues: [focusIssue(), focusIssue({ id: "f3333333-3333-4333-8333-333333333333", number: 2, text_verbatim: "Whether the follow-up was arranged", origin: "expert", status: "confirmed", page: null, terms: [], topic_covered: false })] });
      return HttpResponse.json(focusIssue({ number: 2, origin: "expert", status: "confirmed" }), { status: 201, headers: { etag: '"1"' } });
    }),
  );
  const { user } = renderAt(PATH);
  await user.click(await screen.findByRole("button", { name: "Add an issue of your own" }));
  await user.type(screen.getByLabelText("The issue, in your words"), "Whether the follow-up was arranged");
  await user.click(screen.getByRole("button", { name: "Add this issue" }));
  await waitFor(() => expect(sent).toEqual({ text: "Whether the follow-up was arranged" }));
  const card = await screen.findByRole("article", { name: "Issue 2" });
  expect(within(card).getByText("Whether the follow-up was arranged")).toBeInTheDocument();
  expect(within(card).getByText("You added this")).toBeInTheDocument();
});

test("changing an issue keeps the letter's words on show; removing one sends remove", async () => {
  shown("launch");
  const sent: { body: unknown; ifMatch: string | null }[] = [];
  server.use(
    http.patch("/v1/cases/:caseId/focus/issues/:id", async ({ request }) => {
      sent.push({ body: await request.json(), ifMatch: request.headers.get("if-match") });
      const next = focusIssue({ status: "edited", confirmed_text: "Were the February results acted on?", version: 2 });
      nowFocus({ issues: [next] });
      return HttpResponse.json(next, { headers: { etag: '"2"' } });
    }),
  );
  const { user } = renderAt(PATH);
  const card = await screen.findByRole("article", { name: "Issue 1" });
  await user.click(within(card).getByRole("button", { name: "Edit this issue" }));
  const box = within(card).getByLabelText("Your wording");
  await user.clear(box);
  await user.type(box, "Were the February results acted on?");
  await user.click(within(card).getByRole("button", { name: "Save the wording" }));
  await waitFor(() => expect(sent[0]).toEqual({ body: { text: "Were the February results acted on?" }, ifMatch: '"1"' }));
  expect(await within(card).findByText("Were the February results acted on?")).toBeInTheDocument();
  expect(within(card).getByText("The letter says:")).toBeInTheDocument();
  await user.click(within(card).getByRole("button", { name: "Remove this issue" }));
  await waitFor(() => expect(sent[1]).toEqual({ body: { remove: true }, ifMatch: '"2"' }));
});

test("a stale change reloads the latest and says so", async () => {
  shown("launch");
  server.use(http.patch("/v1/cases/:caseId/focus/issues/:id", () => apiError(412, "stale")));
  const { user } = renderAt(PATH);
  const card = await screen.findByRole("article", { name: "Issue 1" });
  await user.click(within(card).getByRole("button", { name: "Remove this issue" }));
  expect(await screen.findByText(/changed while you were here/i)).toBeInTheDocument();
});

test("confirming sends one request, then offers to carry on", async () => {
  shown("launch", { issues: [focusIssue(), NO_WORDS] });
  let confirmed = 0;
  server.use(
    http.post("/v1/cases/:caseId/focus/confirm", () => {
      confirmed += 1;
      nowFocus({ issues: [focusIssue({ status: "confirmed" }), { ...NO_WORDS, status: "confirmed" }], version: 1 });
      return json({ version: 1, issues: 2, words: 2, changed: true, scoring_queued: true });
    }),
  );
  const { user } = renderAt(PATH);
  await user.click(await screen.findByRole("button", { name: "Confirm issues" }));
  await waitFor(() => expect(confirmed).toBe(1));
  const next = await screen.findByRole("link", { name: "Continue" });
  expect(next).toHaveAttribute("href", `/cases/${CASE_A}/preparing`);
});

// WRONG-015: nothing is searched for an issue with no ticked word, so the expert is told before it is confirmed.
describe("confirming an issue with no ticked word", () => {
  /** A server that warns first and records only once the expert says to go on. */
  function warns(): unknown[] {
    const sent: unknown[] = [];
    shown("launch", { issues: [focusIssue(), NO_WORDS] });
    server.use(
      http.post("/v1/cases/:caseId/focus/confirm", async ({ request }) => {
        const body = (await request.json()) as { without_words?: boolean };
        sent.push(body);
        if (!body.without_words) return apiError(409, "no_words", { issues: [2] });
        nowFocus({ issues: [focusIssue({ status: "confirmed" }), { ...NO_WORDS, status: "confirmed" }], version: 1 });
        return json({ version: 1, issues: 2, words: 2, changed: true, scoring_queued: true });
      }),
    );
    return sent;
  }

  test("warns which issue it is, and going back confirms nothing", async () => {
    const sent = warns();
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: "Confirm issues" }));
    const warning = await screen.findByRole("dialog", { name: "Confirm with no words ticked?" });
    expect(within(warning).getByText(/^No words are ticked for: Issue 2\. We will have no words to look for there/)).toBeInTheDocument();
    await user.click(within(warning).getByRole("button", { name: "Go back and choose words" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(sent).toHaveLength(1);
    expect(screen.queryByRole("link", { name: "Continue" })).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull(); // a choice, not a fault
  });

  test("going on confirms what was on the screen", async () => {
    const sent = warns();
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: "Confirm issues" }));
    await user.click(await screen.findByRole("button", { name: "Confirm without words" }));
    expect(await screen.findByRole("link", { name: "Continue" })).toBeInTheDocument();
    expect(sent[1]).toEqual({ ...(sent[0] as object), without_words: true });
  });
});

describe("dates typed while an issue has no ticked word", () => {
  /** A server that keeps the days typed, shows an issue with no word, and refuses to confirm it unasked. */
  function typedAndBare(): unknown[] {
    const issues = [focusIssue(), NO_WORDS];
    shown("launch", { issues });
    const sent: unknown[] = [];
    server.use(
      http.put("/v1/cases/:caseId/focus/period", async ({ request }) => {
        const period = (await request.json()) as { start: string; end: string };
        sent.push(period);
        nowFocus({ issues, period });
        return json(period);
      }),
      http.post("/v1/cases/:caseId/focus/confirm", async ({ request }) => {
        const body = (await request.json()) as { without_words?: boolean };
        if (!body.without_words) return apiError(409, "no_words", { issues: [2] });
        sent.push("confirm without words");
        return json({ version: 1, issues: 2, words: 2, changed: true, scoring_queued: true });
      }),
    );
    return sent;
  }

  async function typeAndConfirm() {
    const view = renderAt(PATH);
    fireEvent.change(await screen.findByLabelText("First day"), { target: { value: "2021-03-01" } });
    fireEvent.change(screen.getByLabelText("Last day"), { target: { value: "2021-06-30" } });
    await view.user.click(screen.getByRole("button", { name: "Confirm issues" }));
    return view;
  }

  test("going back saves no date: the warning comes before anything is sent", async () => {
    const sent = typedAndBare();
    const { user } = await typeAndConfirm();
    const warning = await screen.findByRole("dialog", { name: "Confirm with no words ticked?" });
    expect(sent).toEqual([]);
    await user.click(within(warning).getByRole("button", { name: "Go back and choose words" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(sent).toEqual([]);
    expect(screen.getByLabelText("First day")).toHaveValue("2021-03-01"); // what was typed is still there
  });

  test("going on saves the dates, then confirms without asking twice", async () => {
    const sent = typedAndBare();
    const { user } = await typeAndConfirm();
    await user.click(await screen.findByRole("button", { name: "Confirm without words" }));
    await waitFor(() => expect(sent).toEqual([{ start: "2021-03-01", end: "2021-06-30" }, "confirm without words"]));
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

test("a refusal this page does not know, from a newer release, asks for the page to be reloaded", async () => {
  shown("launch", { issues: [focusIssue()] });
  server.use(http.post("/v1/cases/:caseId/focus/confirm", () => apiError(409, "a_rule_added_later")));
  const { user } = renderAt(PATH);
  await user.click(await screen.findByRole("button", { name: "Confirm issues" }));
  expect(await screen.findByText("Your work is saved. Reload the page to carry on.")).toBeInTheDocument();
});

test("the screen says that one press also confirms the issues still waiting", async () => {
  const both = (second: "suggested" | "confirmed") => [focusIssue(), { ...focusIssue({ status: second }), id: NO_WORDS.id, number: 2 }];
  shown("launch", { issues: both("suggested") });
  const first = renderAt(PATH);
  expect(await screen.findByText('"Confirm issues" also confirms the 2 issues still marked "Waiting for you".')).toBeInTheDocument();
  first.unmount();
  shown("launch", { issues: both("confirmed") });
  renderAt(PATH);
  expect(await screen.findByText('"Confirm issues" also confirms the issue still marked "Waiting for you".')).toBeInTheDocument();
});

test("there is nothing to confirm without an issue, and the screen says so", async () => {
  shown("launch", { issues: [] });
  renderAt(PATH);
  expect(await screen.findByText(/^There are no issues here yet\. You can add one of your own below/)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Back to what you've been asked" })).toHaveAttribute("href", `/cases/${CASE_A}/questions`);
  expect(screen.queryByRole("button", { name: "Find the issues" })).toBeNull();
  expect(screen.getByRole("button", { name: "Confirm issues" })).toBeDisabled();
});

// WRONG-009: focused review can be on in a case nobody pressed the switch in, so its issues were never looked for.
describe("issues that were never looked for", () => {
  const NONE = "We haven't looked for the issues in this case yet. We can take them from your letter and from any questions you confirmed.";
  const SOME = "Some of the questions you confirmed are not in this list yet, or we haven't looked for issues in your letter.";

  test("an empty list says so and one button finds them", async () => {
    shown("launch", { issues: [], issues_to_find: true });
    let asked = 0;
    server.use(
      http.post("/v1/cases/:caseId/focus/find-issues", () => {
        asked += 1;
        nowFocus({ issues: [focusIssue()], reading: true });
        return json({ found: 1, reading: true });
      }),
    );
    const { user, container } = renderAt(PATH);
    expect(await screen.findByText(NONE)).toBeInTheDocument();
    expect(await axeViolations(container)).toEqual([]);
    await user.click(screen.getByRole("button", { name: "Find the issues" }));
    expect(await screen.findByRole("article", { name: "Issue 1" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Find the issues" })).toBeNull();
    expect(asked).toBe(1);
  });

  test("beside issues already there it says that some are missing", async () => {
    shown("launch", { issues_to_find: true });
    renderAt(PATH);
    expect(await screen.findByText(SOME)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Find the issues" })).toBeInTheDocument();
  });

  test.each([
    ["some issues are there", [focusIssue()]],
    ["there are none", []],
  ])("when the letter could not be read for its issues it says so and leads to reading it again (%s)", async (_what, issues) => {
    shown("launch", { issues, letter_failed: true });
    renderAt(PATH);
    expect(await screen.findByText("We couldn't read your letter for its issues, so some may be missing here. You can read it again under \"What you've been asked\".")).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: "Back to what you've been asked" })).toHaveLength(1);
    expect(screen.queryByText(NONE)).toBeNull();
  });

  test("a refusal is said and the button stays", async () => {
    shown("launch", { issues: [], issues_to_find: true });
    server.use(http.post("/v1/cases/:caseId/focus/find-issues", () => apiError(500, "internal")));
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: "Find the issues" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Find the issues" })).toBeEnabled();
  });
});

test("while the letter is still being read the screen says so", async () => {
  shown("launch", { issues: [], reading: true });
  renderAt(PATH);
  expect(await screen.findByText("We're still reading the letter. The issues will appear here.")).toBeInTheDocument();
});

test("while the letter is still being read and issues are already on show, it says more may come", async () => {
  shown("launch", { reading: true });
  renderAt(PATH);
  expect(await screen.findByText("We're still reading the letter. More issues may appear below.")).toBeInTheDocument();
  expect(screen.queryByText(/The issues will appear here/)).not.toBeInTheDocument();
});

test("the lead says what is done to the order, not what matters, and asks for a tick (FR-02, FR-13)", async () => {
  shown("launch");
  renderAt(PATH);
  expect(await screen.findByText("These are the issues in the letter, in its own words. We look for the words you tick, and entries our searches picked up come first. Nothing is hidden. You can always read every page in page order.")).toBeInTheDocument();
  expect(screen.getByText("Tick the ones that help. We only look for the words you tick.")).toBeInTheDocument();
  expect(document.body.textContent).not.toMatch(/matter/i);
});

describe("ticking words", () => {
  const WORDS = [focusTerm({ ticked: false }), focusTerm({ id: "e2222222-2222-4222-8222-222222222222", term: "ferritin", ticked: false })];

  /** A server that keeps ticks but answers slowly, and refuses a version that is not the latest. */
  function slow() {
    const calls: string[] = [];
    let terms = WORDS;
    server.use(
      http.get("/v1/cases/:caseId/focus", async () => {
        const body = focus({ issues: [focusIssue({ terms })] });
        await delay(60);
        return json(body);
      }),
      http.patch("/v1/cases/:caseId/focus/terms/:id", async ({ request, params }) => {
        const { ticked } = (await request.json()) as { ticked: boolean };
        const now = terms.find((w) => w.id === params.id)!;
        await delay(60);
        if (request.headers.get("if-match") !== `"${now.version}"`) return apiError(412, "stale");
        const next = { ...now, ticked, status: ticked ? "accepted" : "removed", version: now.version + 1 };
        terms = terms.map((w) => (w.id === next.id ? next : w));
        calls.push(`${now.term} ${ticked}`);
        return json(next);
      }),
      http.post("/v1/cases/:caseId/focus/confirm", () => {
        calls.push("confirm");
        return json({ version: 1, issues: 1, words: 1, changed: true, scoring_queued: true });
      }),
    );
    return calls;
  }

  test("one click registers at once, and another word can be ticked straight after", async () => {
    shown("launch");
    const calls = slow();
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("checkbox", { name: "anaemia" }));
    expect(screen.getByRole("checkbox", { name: "anaemia" })).toBeChecked();
    expect(screen.getByText("1 issue · 1 word ticked")).toBeInTheDocument();
    await user.click(screen.getByRole("checkbox", { name: "ferritin" }));
    expect(screen.getByRole("checkbox", { name: "ferritin" })).toBeChecked();
    await waitFor(() => expect([...calls].sort()).toEqual(["anaemia true", "ferritin true"]));
    await delay(200);
    expect(screen.getByRole("checkbox", { name: "anaemia" })).toBeChecked();
    expect(screen.getByRole("checkbox", { name: "ferritin" })).toBeChecked();
  });

  test("changing your mind before the first answer comes back ends as you left it", async () => {
    shown("launch");
    const calls = slow();
    const { user } = renderAt(PATH);
    const box = await screen.findByRole("checkbox", { name: "anaemia" });
    await user.click(box);
    await user.click(box);
    expect(box).not.toBeChecked();
    await waitFor(() => expect(calls).toEqual(["anaemia true", "anaemia false"]));
    await delay(200);
    expect(box).not.toBeChecked();
    expect(screen.queryByText(/changed while you were here/i)).not.toBeInTheDocument();
  });

  test("Confirm waits for a word just ticked, so it is never left out", async () => {
    shown("launch");
    const calls = slow();
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("checkbox", { name: "anaemia" }));
    await user.click(screen.getByRole("button", { name: "Confirm issues" }));
    await waitFor(() => expect(calls).toEqual(["anaemia true", "confirm"]));
  });

  test("a tick the server refuses goes back and says so, and nothing is confirmed", async () => {
    shown("launch", { issues: [focusIssue({ terms: WORDS })] });
    const calls = slow();
    server.use(http.patch("/v1/cases/:caseId/focus/terms/:id", async () => { await delay(60); return apiError(500, "server_error"); }));
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("checkbox", { name: "anaemia" }));
    await user.click(screen.getByRole("button", { name: "Confirm issues" }));
    expect(await within(screen.getByRole("article", { name: "Issue 1" })).findByRole("alert")).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "anaemia" })).not.toBeChecked();
    expect(calls).toEqual([]);
  });
});

describe("a tick that fails (review of FR-02)", () => {
  const OFF = focusTerm({ ticked: false });
  const ON = focusTerm({ ticked: true, status: "accepted", version: 2 });

  /** A server that keeps the first tick, however its answer fares, and records whether anything was confirmed. */
  function keeps(patch: (sent: boolean, nth: number) => Promise<Response>) {
    let nth = 0;
    let confirmed = 0;
    let reload = 0;
    nowFocus({ issues: [focusIssue({ terms: [OFF] })] });
    server.use(
      http.patch("/v1/cases/:caseId/focus/terms/:id", async ({ request }) => {
        const { ticked } = (await request.json()) as { ticked: boolean };
        nth += 1;
        server.use(
          http.get("/v1/cases/:caseId/focus", async () => {
            reload += 1;
            await delay(80);
            return json(focus({ issues: [focusIssue({ terms: [ON] })], fingerprint: "b".repeat(64) }));
          }),
        );
        return patch(ticked, nth);
      }),
      http.post("/v1/cases/:caseId/focus/confirm", () => {
        confirmed += 1;
        return json({ version: 1, issues: 1, words: 1, changed: true, scoring_queued: true });
      }),
    );
    return { confirmed: () => confirmed, reloads: () => reload };
  }

  test("an untick that fails after the tick was kept shows the word ticked, as the server holds it", async () => {
    shown("launch");
    keeps(async (ticked) => {
      await delay(40);
      return ticked ? json(ON) : apiError(500, "server_error");
    });
    const { user } = renderAt(PATH);
    const box = await screen.findByRole("checkbox", { name: "anaemia" });
    await user.click(box);
    await user.click(box);
    expect(await within(screen.getByRole("article", { name: "Issue 1" })).findByRole("alert")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("checkbox", { name: "anaemia" })).toBeChecked());
    expect(screen.getByText("1 issue · 1 word ticked")).toBeInTheDocument();
  });

  test("a tick whose answer is lost is shown as the server holds it, and is not confirmed while it shows unticked", async () => {
    shown("launch");
    const server_ = keeps(async () => {
      await delay(20);
      return HttpResponse.error();
    });
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("checkbox", { name: "anaemia" }));
    await within(screen.getByRole("article", { name: "Issue 1" })).findByRole("alert");
    expect(screen.getByRole("checkbox", { name: "anaemia" })).not.toBeChecked(); // the latest is on its way
    await user.click(screen.getByRole("button", { name: "Confirm issues" }));
    await waitFor(() => expect(screen.getByRole("checkbox", { name: "anaemia" })).toBeChecked());
    expect(await screen.findByText(CHANGED_FIRST)).toBeInTheDocument();
    expect(server_.confirmed()).toBe(0);
    await user.click(screen.getByRole("button", { name: "Confirm issues" }));
    await waitFor(() => expect(server_.confirmed()).toBe(1)); // now the expert has seen it
  });
});

describe("Confirm says what the expert saw (review of FR-02)", () => {
  const seenByServer = () => {
    const sent: unknown[] = [];
    server.use(
      http.post("/v1/cases/:caseId/focus/confirm", async ({ request }) => {
        sent.push(await request.json());
        return json({ version: 1, issues: 1, words: 2, changed: true, scoring_queued: true });
      }),
    );
    return sent;
  };
  const LATE = focusIssue({ id: "f9999999-9999-4999-8999-999999999999", number: 2, text_verbatim: "Whether the late issue was seen.", terms: [] });

  test("it sends back the fingerprint of what is on the screen", async () => {
    shown("launch", { fingerprint: "c".repeat(64) });
    const sent = seenByServer();
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: "Confirm issues" }));
    await waitFor(() => expect(sent).toEqual([{ seen: "c".repeat(64) }]));
  });

  test.each([
    ["an issue read late from the letter", { issues: [focusIssue(), LATE] }],
    ["a word unticked in another tab", { issues: [focusIssue({ terms: [focusTerm({ ticked: false, version: 2 })] })] }],
    ["dates changed in another tab", { period: { start: "2023-01-01", end: "2023-12-31" } }],
    ["the date of the event changed in another tab", { index_date: "2024-02-19" }],
  ])("%s is shown first, and nothing is confirmed until the expert has seen it", async (_what, latest) => {
    shown("launch");
    const sent = seenByServer();
    const { user } = renderAt(PATH);
    await screen.findByRole("article", { name: "Issue 1" });
    nowFocus({ ...latest, fingerprint: "d".repeat(64) });
    await user.click(screen.getByRole("button", { name: "Confirm issues" }));
    expect(await screen.findByText(CHANGED_FIRST)).toBeInTheDocument();
    expect(sent).toEqual([]);
    expect(screen.queryByText(SAVED)).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Confirm issues" }));
    await waitFor(() => expect(sent).toEqual([{ seen: "d".repeat(64) }]));
  });

  test("a change that lands at the last moment is refused by the server, and the screen shows it and says so", async () => {
    shown("launch");
    server.use(
      http.post("/v1/cases/:caseId/focus/confirm", () => {
        nowFocus({ issues: [focusIssue(), LATE] });
        return apiError(409, "focus_changed");
      }),
    );
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: "Confirm issues" }));
    expect(await screen.findByText(CHANGED_FIRST)).toBeInTheDocument();
    expect(await screen.findByRole("article", { name: "Issue 2" })).toBeInTheDocument();
    expect(screen.queryByText(SAVED)).not.toBeInTheDocument();
  });

  test("the dates cannot be changed while Confirm is on its way", async () => {
    shown("launch");
    server.use(http.post("/v1/cases/:caseId/focus/confirm", async () => { await delay(150); return apiError(500, "server_error"); }));
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: "Confirm issues" }));
    const fields = ["First day", "Last day", "Date of the event the case is about"].map((name) => screen.getByLabelText(name));
    for (const field of fields) expect(field).toHaveAttribute("readonly");
    await waitFor(() => { for (const field of fields) expect(field).not.toHaveAttribute("readonly"); });
  });
});

describe("words typed but not saved (review of FR-19)", () => {
  const UNSAVED = "You typed this but have not saved it. Please save it or cancel it, then confirm.";
  test.each([
    ["an issue's new wording", "Edit this issue", "Your wording"],
    ["a word", "Add your own word", "Your word"],
    ["an issue", "Add an issue of your own", "The issue, in your words"],
  ])("Confirm stops at %s, says so beside it and moves there", async (_what, open, label) => {
    shown("launch");
    const sent = confirmable();
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: open }));
    await user.type(screen.getByLabelText(label), "half typed");
    await user.click(screen.getByRole("button", { name: "Confirm issues" }));
    expect(await screen.findByText(UNSAVED)).toBeInTheDocument();
    expect(screen.getByLabelText(label)).toHaveFocus();
    expect(sent).toEqual([]);
    expect(screen.queryByText(SAVED)).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await user.click(screen.getByRole("button", { name: "Confirm issues" }));
    await waitFor(() => expect(sent).toEqual(["confirm"]));
  });

  test("a box left open with nothing new in it does not stop Confirm", async () => {
    shown("launch");
    const sent = confirmable();
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: "Edit this issue" }));
    await user.click(screen.getByRole("button", { name: "Add your own word" }));
    await user.click(screen.getByRole("button", { name: "Confirm issues" }));
    await waitFor(() => expect(sent).toEqual(["confirm"]));
  });
});

test.each([
  [1, "We unticked 1 suggested word that had been ticked for you. Tick the ones you want, then confirm."],
  [12, "We unticked 12 suggested words that had been ticked for you. Tick the ones you want, then confirm."],
])("when we unticked %i of the words, the screen says why, and not that the expert changed something", async (count, message) => {
  shown("launch", { unticked_for_you: count, version: 1, pending_changes: true, issues: [focusIssue({ status: "confirmed" })] });
  renderAt(PATH);
  expect(await screen.findByText(message)).toBeInTheDocument();
  expect(screen.queryByText(/You have changes/)).not.toBeInTheDocument();
});

describe("the way in from the questions", () => {
  const locked = questions({ locked: true, questions: [], assumptions: [] });
  test("with the flag on, once the questions are confirmed, Continue leads to the issues", async () => {
    inCase("launch");
    flagsOn("focus_filter");
    const done = { ...locked, total: 1, confirmed_count: 1 };
    server.use(http.get("/v1/cases/:caseId/questions", () => json(done)));
    renderAt(`/cases/${CASE_A}/questions`);
    const next = await screen.findByRole("link", { name: "Continue" });
    expect(next).toHaveAttribute("href", PATH);
  });
  test("with the flag off, Continue goes on as before", async () => {
    inCase("launch");
    const done = { ...locked, total: 1, confirmed_count: 1 };
    server.use(http.get("/v1/cases/:caseId/questions", () => json(done)));
    renderAt(`/cases/${CASE_A}/questions`);
    const next = await screen.findByRole("link", { name: "Continue" });
    expect(next).toHaveAttribute("href", `/cases/${CASE_A}/preparing`);
  });
});

describe("changes made after the first confirm", () => {
  const CHANGED = focusIssue({ status: "confirmed", terms: [focusTerm(), focusTerm({ id: "e2222222-2222-4222-8222-222222222222", term: "ferritin", origin: "expert", status: "accepted" })] });

  test("are not called confirmed: the screen says there are changes to confirm and Confirm is the main action", async () => {
    shown("launch", { issues: [CHANGED], version: 1, pending_changes: true });
    renderAt(PATH);
    expect(await screen.findByText("You have changes that are not confirmed yet. Please confirm so they are used.")).toBeInTheDocument();
    expect(screen.queryByText(/Your issues are confirmed/)).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Continue" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Confirm issues" })).toBeEnabled();
  });

  test("lists updated since then wait for a confirm too, and the screen says so, not that the expert changed something", async () => {
    shown("launch", { issues: [CHANGED], version: 1, pending_changes: false, packs_updated: true });
    renderAt(PATH);
    expect(await screen.findByText("The lists Avodeck uses have been updated. Confirm again so your reading order is sorted with them.")).toBeInTheDocument();
    expect(screen.queryByText(/You have changes/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Your issues are confirmed/)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Confirm issues" })).toBeEnabled();
    expect(screen.queryByRole("link", { name: "Continue" })).not.toBeInTheDocument();
  });

  test("Confirm records them, and only then is the screen done and Continue offered", async () => {
    shown("launch", { issues: [CHANGED], version: 1, pending_changes: true });
    let confirmed = 0;
    server.use(
      http.post("/v1/cases/:caseId/focus/confirm", () => {
        confirmed += 1;
        nowFocus({ issues: [CHANGED], version: 2, pending_changes: false });
        return json({ version: 2, issues: 1, words: 2, changed: true, scoring_queued: true });
      }),
    );
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: "Confirm issues" }));
    await waitFor(() => expect(confirmed).toBe(1));
    expect(await screen.findByRole("link", { name: "Continue" })).toHaveAttribute("href", `/cases/${CASE_A}/preparing`);
    expect(screen.getByText(/Your issues are confirmed/)).toBeInTheDocument();
    expect(screen.queryByText(/not confirmed yet/)).not.toBeInTheDocument();
  });

  test("with nothing changed the screen is done as before", async () => {
    shown("launch", { issues: [CHANGED], version: 1, pending_changes: false });
    renderAt(PATH);
    expect(await screen.findByRole("link", { name: "Continue" })).toBeInTheDocument();
    expect(screen.queryByText(/not confirmed yet/)).not.toBeInTheDocument();
  });
});

describe("the date of the event the case is about", () => {
  test("is one optional date with a plain label and help line, shows the saved date and passes axe", async () => {
    shown("launch", { index_date: "2024-02-19" });
    const { container } = renderAt(PATH);
    const field = await screen.findByLabelText("Date of the event the case is about");
    expect(field).toHaveValue("2024-02-19");
    expect(field).toHaveAttribute("type", "date");
    expect(screen.getByText("Optional. If you give a date, records from the days around it are always shown to you. Nothing is hidden.")).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/index|incident window/i);
    expect(await axeViolations(container)).toEqual([]);
  });

  test("Confirm saves the date, and clearing it saves no date", async () => {
    shown("launch");
    const sent = confirmable();
    const { user } = renderAt(PATH);
    await user.type(await screen.findByLabelText("Date of the event the case is about"), "2024-02-19");
    await user.click(screen.getByRole("button", { name: "Confirm issues" }));
    await waitFor(() => expect(sent).toEqual([{ index_date: "2024-02-19" }, "confirm"]));
    await screen.findByText(SAVED);
    await user.clear(screen.getByLabelText("Date of the event the case is about"));
    await user.click(screen.getByRole("button", { name: "Confirm issues" }));
    await waitFor(() => expect(sent).toEqual([{ index_date: "2024-02-19" }, "confirm", { index_date: null }, "confirm"]));
  });

  test("shows a different saved date after a reload, but never replaces what is being typed", async () => {
    shown("launch", { index_date: "2024-02-19" });
    server.use(
      http.patch("/v1/cases/:caseId/focus/terms/:id", () => {
        nowFocus({ index_date: "2024-03-01" }); // changed elsewhere since the page was loaded
        return HttpResponse.json(focusTerm({ ticked: false, status: "removed", version: 2 }), { headers: { etag: '"2"' } });
      }),
    );
    const { user } = renderAt(PATH);
    const field = await screen.findByLabelText("Date of the event the case is about");
    expect(field).toHaveValue("2024-02-19");
    await user.click(within(await screen.findByRole("article", { name: "Issue 1" })).getByRole("checkbox", { name: "anaemia" }));
    await waitFor(() => expect(screen.getByLabelText("Date of the event the case is about")).toHaveValue("2024-03-01"));
  });

  test("a reload that brings the same saved date leaves what is being typed alone", async () => {
    shown("launch", { index_date: "2024-02-19" });
    server.use(
      http.patch("/v1/cases/:caseId/focus/terms/:id", () => {
        nowFocus({ index_date: "2024-02-19", issues: [focusIssue({ terms: [focusTerm({ ticked: false, status: "removed", version: 2 })] })] });
        return HttpResponse.json(focusTerm({ ticked: false, status: "removed", version: 2 }), { headers: { etag: '"2"' } });
      }),
    );
    const { user } = renderAt(PATH);
    const field = await screen.findByLabelText("Date of the event the case is about");
    await user.clear(field);
    await user.type(field, "2024-02-20");
    await user.click(within(await screen.findByRole("article", { name: "Issue 1" })).getByRole("checkbox", { name: "anaemia" }));
    await waitFor(() => expect(screen.getByText("1 issue · 0 words ticked")).toBeInTheDocument());
    expect(screen.getByLabelText("Date of the event the case is about")).toHaveValue("2024-02-20");
  });

  test("a date in the future shows a plain message, keeps what was typed and confirms nothing", async () => {
    shown("launch");
    const sent = confirmable();
    server.use(http.put("/v1/cases/:caseId/focus/index-date", () => apiError(422, "invalid")));
    const { user } = renderAt(PATH);
    const field = await screen.findByLabelText("Date of the event the case is about");
    await user.type(field, "2999-01-01");
    await user.click(screen.getByRole("button", { name: "Confirm issues" }));
    expect(await screen.findByText("That date can't be used. It must be a day that has already happened.")).toBeInTheDocument();
    expect(screen.getByLabelText("Date of the event the case is about")).toHaveValue("2999-01-01");
    expect(screen.getByLabelText("Date of the event the case is about")).toHaveFocus();
    expect(sent).toEqual([]);
  });
});

// Every case has a choice of its own from the day it is made (BLOCKS-002), so "off" does not say who switched it off.
test.each([null, false])("with focused review off it never claims the expert switched it off (choice %s)", async (case_choice) => {
  inCase("launch");
  nowFocusChoice({ available: true, case_choice, on: false });
  renderAt(PATH);
  expect(await screen.findByText(/"Focus on the issues in this case" is off\./)).toBeInTheDocument();
  expect(screen.queryByText(/You've switched off/)).toBeNull();
});

describe("the card Must read in full (decision 0048)", () => {
  const SET = { start: "2024-01-01", end: "2024-06-30" };
  const NEEDED = /Before you confirm, please give the first and last day you will read in full/;
  const card = () => screen.findByRole("form", { name: "Must read in full" });
  const confirm = () => screen.getByRole("button", { name: "Confirm issues" });

  test("shows the saved dates, says plainly what they mean, and passes axe", async () => {
    shown("launch", { period: SET });
    const { container } = renderAt(PATH);
    const form = await card();
    expect(within(form).getByLabelText("First day")).toHaveValue("2024-01-01");
    expect(within(form).getByLabelText("Last day")).toHaveValue("2024-06-30");
    expect(within(form).getByLabelText("First day")).toHaveAttribute("type", "date");
    expect(within(form).getByText("Every entry dated from the first day to the last day")).toBeInTheDocument();
    expect(within(form).getByText("Every entry with no date")).toBeInTheDocument();
    expect(within(form).getByText("The kinds of record that are always read in full")).toBeInTheDocument();
    expect(within(form).getByText("Our searches put everything else in a suggested reading order. Nothing is hidden.")).toBeInTheDocument();
    expect(form.textContent).not.toMatch(/relevan|score|%|period/i);
    expect(await axeViolations(container)).toEqual([]);
  });

  test.each([
    ["1948-03-01", "2024-02-29", "That is 76 years. You must read every entry dated in that time."],
    ["2023-01-01", "2024-02-29", "That is 1 year and 2 months. You must read every entry dated in that time."],
    ["2024-03-01", "2024-08-31", "That is 6 months. You must read every entry dated in that time."],
    ["2024-01-31", "2024-03-01", "That is 1 month and 2 days. You must read every entry dated in that time."],
    ["2024-01-15", "2024-02-15", "That is 1 month and 1 day. You must read every entry dated in that time."],
    ["2024-02-19", "2024-02-19", "That is 1 day. You must read every entry dated in that time."],
  ])("from %s to %s it says how long that is, before anything is confirmed", async (start, end, words) => {
    shown("launch", { period: { start, end } });
    renderAt(PATH);
    expect(within(await card()).getByText(words)).toBeInTheDocument();
  });

  test("it says how long the typed days are, and says nothing while they make no span", async () => {
    shown("launch", { period: null });
    const { user } = renderAt(PATH);
    const form = await card();
    await user.type(within(form).getByLabelText("First day"), "2024-02-01");
    expect(within(form).queryByText(/^That is/)).not.toBeInTheDocument();
    await user.type(within(form).getByLabelText("Last day"), "2024-01-01");
    expect(within(form).queryByText(/^That is/)).not.toBeInTheDocument();
    await user.clear(within(form).getByLabelText("Last day"));
    await user.type(within(form).getByLabelText("Last day"), "2024-02-10");
    expect(within(form).getByText("That is 10 days. You must read every entry dated in that time.")).toBeInTheDocument();
  });

  test("Confirm is the only button that saves: it sends the days and the date of the event, then confirms, and says so", async () => {
    shown("launch", { period: null });
    const sent = confirmable();
    const { user } = renderAt(PATH);
    const form = await card();
    expect(screen.queryByRole("button", { name: /save/i })).not.toBeInTheDocument();
    await user.type(within(form).getByLabelText("First day"), "2024-02-01");
    await user.type(within(form).getByLabelText("Last day"), "2024-03-31");
    await user.type(screen.getByLabelText("Date of the event the case is about"), "2024-02-19");
    await user.click(confirm());
    await waitFor(() => expect(sent).toEqual([{ start: "2024-02-01", end: "2024-03-31" }, { index_date: "2024-02-19" }, "confirm"]));
    expect(await screen.findByText(SAVED)).toBeInTheDocument();
    expect(await screen.findByRole("link", { name: "Continue" })).toBeInTheDocument();
    expect(within(await card()).getByLabelText("First day")).toHaveValue("2024-02-01");
  });

  test("days changed after a confirm are called not confirmed, and are not said to be saved", async () => {
    shown("launch", { period: SET, version: 1, issues: [focusIssue({ status: "confirmed" })] });
    confirmable();
    const { user } = renderAt(PATH);
    const form = await card();
    await user.click(confirm());
    expect(await screen.findByText(SAVED)).toBeInTheDocument();
    await user.clear(within(form).getByLabelText("Last day"));
    await user.type(within(form).getByLabelText("Last day"), "2024-07-31");
    expect(screen.getByText("You have changes that are not confirmed yet. Please confirm so they are used.")).toBeInTheDocument();
    expect(screen.queryByText(SAVED)).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Continue" })).not.toBeInTheDocument();
  });

  test("with only one day given it asks for both and sends nothing", async () => {
    shown("launch", { period: null });
    let sent = 0;
    server.use(http.put("/v1/cases/:caseId/focus/period", () => { sent += 1; return json(SET); }));
    const { user } = renderAt(PATH);
    const form = await card();
    await user.type(within(form).getByLabelText("First day"), "2024-02-01");
    await user.click(confirm());
    expect(await within(form).findByText("Please give both the first day and the last day.")).toBeInTheDocument();
    expect(within(form).getByLabelText("Last day")).toHaveFocus(); // the one left empty
    expect(sent).toBe(0);
  });

  test.each([
    ["the last day comes before the first", "2024-03-31", "2024-02-01", "The last day is before the first day. Please check both days."],
    ["the last day has not happened yet", "2024-03-31", "2999-02-01", "The last day can't be in the future. It must be a day that has already happened."],
  ])("when %s it says that alone, moves to the last day and keeps what was typed", async (_why, start, end, message) => {
    shown("launch", { period: null });
    const sent = confirmable();
    server.use(http.put("/v1/cases/:caseId/focus/period", () => apiError(422, "invalid")));
    const { user } = renderAt(PATH);
    const form = await card();
    await user.type(within(form).getByLabelText("First day"), start);
    await user.type(within(form).getByLabelText("Last day"), end);
    await user.click(confirm());
    expect((await within(form).findByRole("alert")).textContent).toBe(message);
    expect(within(form).getByLabelText("Last day")).toHaveFocus();
    expect(within(form).getByLabelText("First day")).toHaveValue(start);
    expect(within(form).getByLabelText("Last day")).toHaveValue(end);
    expect(sent).toEqual([]);
  });

  test("confirming without them explains what is needed and moves to the first day", async () => {
    shown("launch", { period: null });
    server.use(http.post("/v1/cases/:caseId/focus/confirm", () => apiError(422, "invalid")));
    const { user } = renderAt(PATH);
    const form = await card();
    await user.click(screen.getByRole("button", { name: "Confirm issues" }));
    expect(await within(form).findByRole("alert")).toHaveTextContent(NEEDED);
    expect(within(form).getByLabelText("First day")).toHaveFocus();
  });

  test("a case confirmed with only the date of the event is asked for the dates and is not called done", async () => {
    shown("launch", { period: null, index_date: "2024-02-19", version: 1, issues: [focusIssue({ status: "confirmed" })] });
    renderAt(PATH);
    const form = await card();
    expect(within(form).getByText(/You gave the date of the event before\. We now need a first day and a last day/)).toBeInTheDocument();
    expect(screen.queryByText(/Your issues are confirmed/)).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Continue" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Confirm issues" })).toBeEnabled();
  });

  test("a reload shows dates changed elsewhere, but leaves what is being typed alone when they are the same", async () => {
    shown("launch", { period: SET });
    let next = SET;
    server.use(
      http.patch("/v1/cases/:caseId/focus/terms/:id", () => {
        nowFocus({ period: next, issues: [focusIssue({ terms: [focusTerm({ ticked: next !== SET })] })] });
        return HttpResponse.json(focusTerm(), { headers: { etag: '"2"' } });
      }),
    );
    const { user } = renderAt(PATH);
    const form = await card();
    await user.clear(within(form).getByLabelText("Last day"));
    await user.type(within(form).getByLabelText("Last day"), "2024-07-31");
    await user.click(screen.getByRole("checkbox", { name: "anaemia" }));
    await waitFor(() => expect(screen.getByText("1 issue · 0 words ticked")).toBeInTheDocument());
    expect(within(form).getByLabelText("Last day")).toHaveValue("2024-07-31");
    next = { start: "2023-01-01", end: "2023-12-31" };
    await user.click(screen.getByRole("checkbox", { name: "anaemia" }));
    await waitFor(() => expect(within(form).getByLabelText("Last day")).toHaveValue("2023-12-31"));
    expect(within(form).getByLabelText("First day")).toHaveValue("2023-01-01");
  });
});

describe("what a confirm changed (FR-18)", () => {
  async function confirmed(numbers: object) {
    shown("launch");
    server.use(
      http.post("/v1/cases/:caseId/focus/confirm", () => {
        nowFocus({ issues: [focusIssue({ status: "confirmed" })], version: 2 });
        return json({ version: 2, issues: 1, words: 2, changed: true, scoring_queued: true, ...numbers });
      }),
    );
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: "Confirm issues" }));
    await screen.findByText(SAVED);
  }

  test.each([
    [957, 949, "You must now read 949 entries in full. Before this it was 957."],
    [1200, 1, "You must now read 1 entry in full. Before this it was 1,200."],
    [12, 12, "You must still read 12 entries in full, the same number as before."],
  ])("from %i to %i entries, it says both numbers and no time", async (before, now, words) => {
    await confirmed({ must_read_before: before, must_read_now: now });
    expect(screen.getByText(words)).toHaveAttribute("role", "status");
    expect(screen.getByText(words).textContent).not.toMatch(/hour|minute/i);
  });

  test("with no number from before it says nothing of one", async () => {
    await confirmed({ must_read_before: null, must_read_now: null });
    expect(screen.queryByText(/must (now|still) read/)).not.toBeInTheDocument();
  });
});

describe("with every issue taken out", () => {
  const OUT = [focusIssue({ status: "removed" })];

  test("a case confirmed before is confirmed once more, and the words we unticked stop waiting", async () => {
    shown("launch", { issues: OUT, version: 1, pending_changes: true, unticked_for_you: 2 });
    let sent = 0;
    server.use(
      http.post("/v1/cases/:caseId/focus/confirm", () => {
        sent += 1;
        nowFocus({ issues: OUT, version: 2 });
        return json({ version: 2, issues: 0, words: 0, changed: true, scoring_queued: true });
      }),
    );
    const { user } = renderAt(PATH);
    expect(await screen.findByText("We unticked 2 suggested words that had been ticked for you, on issues you have since taken out. Confirm to clear this.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Confirm issues" }));
    expect(await screen.findByText("This is confirmed with no issues. You will still need to read the records in \"Must read in full\".")).toBeInTheDocument();
    expect(sent).toBe(1);
    expect(screen.queryByText(/We unticked/)).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Continue" })).toBeInTheDocument();
  });

  test("it says that this waits for a confirm", async () => {
    shown("launch", { issues: OUT, version: 1, pending_changes: true });
    renderAt(PATH);
    expect(await screen.findByText("You have taken out every issue. Confirm so this is used. You will still need to read the records in \"Must read in full\".")).toBeInTheDocument();
  });

  test("without the dates to read in full, Confirm asks for them", async () => {
    shown("launch", { issues: OUT, version: 1, pending_changes: true, period: null });
    server.use(http.post("/v1/cases/:caseId/focus/confirm", () => apiError(409, "no_issues")));
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: "Confirm issues" }));
    await waitFor(() => expect(screen.getByLabelText("First day")).toHaveFocus());
  });

  test("a case never confirmed has nothing to confirm", async () => {
    shown("launch", { issues: OUT, pending_changes: false });
    renderAt(PATH);
    expect(await screen.findByRole("button", { name: "Confirm issues" })).toBeDisabled();
  });
});
