// Review findings on page states (ADR 0050): what is shown beside what was pressed, what the expert is told, and the
// screen keeping up while the bundle is still being processed.
import { act, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { fieldWord } from "../../foundation/lib/packWords";
import type { Schemas } from "../../foundation/platform-client";
import { FakeEventSource, liveJob } from "../../test/eventSource";
import { launchPack } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { CASE_ID, fact } from "./testData";
import { mockReader, stubPagePictures, type ReaderOpts } from "./testing";
import "./index";

const PATH = `/cases/${CASE_ID}/read/118`;
const reading = (over: Partial<Schemas["ReadingState"]> = {}): Schemas["ReadingState"] => ({
  enabled: true, total: 10, processed: 10, pages_with_facts: 1, complete: true, unsorted_pages: [],
  pages: [{ page_no: 118, state: "checked", checked_by_you: false }],
  ...over,
});
const open = (review: Partial<Schemas["PageReviewOut"]>, over: ReaderOpts = {}): ReaderOpts => ({ alreadyRead: true, readingState: reading(), review, ...over });
const f = fact(1);
const words = [{ word_id: "w1", text: "7.1", box: null }, { word_id: "w2", text: "1.7", box: null }];
const conflict = { fact_id: f.id, needs: ["conflict" as const], conflicts: [{ field: "date", first_word_ids: ["w1"], other_word_ids: [["w2"]] }], duplicates: [] };

beforeEach(stubPagePictures);

describe("what the expert is told", () => {
  test.each([
    ["served_use_supplementary", /write a supplementary report/],
    ["other_note_first", "Deal with the other note on this finding first, then choose again."],
    ["cannot_swap", "This part can't be swapped here. Mark the finding as not right instead."],
  ] as const)("a %s refusal is said in its own words, beside the card", async (code, text) => {
    mockReader(launchPack, { ...open({ items: [conflict] }), facts: [f], words, reviewRefused: { status: code === "cannot_swap" ? 422 : 409, code } });
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: "Keep “1.7”" }));
    const message = await screen.findByText(text);
    expect(message.closest(".rd-open")).toContainElement(screen.getByRole("button", { name: "Keep “1.7”" }));
    expect(screen.queryByText(/This page changed/)).not.toBeInTheDocument();
  });

  test("a refusal about a part of the page is said beside that part", async () => {
    mockReader(launchPack, { ...open({ regions: [{ id: "r1", word_ids: ["w1"], reason: "not_asked", disposition: null, checked_by_you: false }] }), words, reviewRefused: { status: 409, code: "changed" } });
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: "Nothing to record there" }));
    const message = await screen.findByText(/This page changed/);
    expect(message.closest(".rd-open__choices")).toContainElement(screen.getByRole("button", { name: "Nothing to record there" }));
  });

  test("the question about two readings names the part", async () => {
    mockReader(launchPack, { ...open({ items: [conflict] }), facts: [f], words });
    renderAt(PATH);
    const label = fieldWord(launchPack, f.kind, "date");
    expect(await screen.findByText(`We read “${label}” in two ways. Which is right?`)).toBeInTheDocument();
  });

  test("the choices cannot be pressed when the words did not load, and it says so", async () => {
    mockReader(launchPack, { ...open({ items: [conflict] }), facts: [f], wordsRefused: true });
    renderAt(PATH);
    expect(await screen.findByText("We couldn't load the words on this page. Reload the page to try again.")).toBeInTheDocument();
    for (const button of screen.getAllByRole("button", { name: /^Keep/ })) expect(button).toBeDisabled();
  });

  test("a fact that only waits for the new information to be checked says so on its card", async () => {
    mockReader(launchPack, { ...open({ new_information: true, late_facts: [f.id] }), facts: [f] });
    renderAt(PATH);
    expect(await screen.findByText("This is new since you read the page. Press “I've checked it” below before checking it.")).toBeInTheDocument();
  });

  test("a part the expert looked at says so beside it", async () => {
    mockReader(launchPack, { ...open({ regions: [{ id: "r1", word_ids: ["w1"], reason: "not_asked", disposition: null, checked_by_you: true }] }), words });
    renderAt(PATH);
    const parts = await screen.findByRole("region", { name: "Parts of this page to check yourself" });
    expect(within(parts).getByText("Page image checked by you")).toBeInTheDocument();
  });

  test.each([
    ["Keep it as it is", { needs: ["incomplete" as const] }, { item: "incomplete", choice: "complete_as_is" }],
    ["Both stand", { needs: ["possible_duplicate" as const], duplicates: [{ fact_id: fact(2).id, page_no: 118, result_version: 3 }] }, { item: "possible_duplicate", choice: "both_stand", other_fact_id: fact(2).id, other_result_version: 3 }],
  ])("%s", async (label, item, sent) => {
    const api = mockReader(launchPack, { ...open({ items: [{ fact_id: f.id, conflicts: [], duplicates: [], ...item }] }), facts: [f] });
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: label }));
    await waitFor(() => expect(api.reviewPosts[0]?.body).toEqual({ result_hash: "a".repeat(64), ...sent }));
  });
});

describe("while the bundle is still being processed", () => {
  const emit = (done: number) => act(() => FakeEventSource.open()[0]!.emitJobs([liveJob({ step_done: done, step_total: 10 })]));

  afterEach(() => vi.useRealTimers());
  const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

  test("one job moving many pages refreshes the counts and the open page, until it is complete", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const api = mockReader(launchPack, open({}, { readingState: reading({ complete: false, processed: 1 }) }));
    renderAt(PATH);
    await screen.findByText("Pages processed: 1 of 10");
    await waitFor(() => expect(api.reviewRequests).toBeGreaterThan(0));
    await waitFor(() => expect(FakeEventSource.open()).toHaveLength(1));
    emit(1);
    await pass(2500); // past the pause between reloads
    const reviews = api.reviewRequests;
    api.readingState = reading({ complete: false, processed: 5 });
    emit(5); // only the counts moved
    expect(await screen.findByText("Pages processed: 5 of 10")).toBeInTheDocument();
    await waitFor(() => expect(api.reviewRequests).toBeGreaterThan(reviews));
    api.readingState = reading({ complete: true, processed: 10 });
    await pass(2500);
    emit(10);
    await screen.findByText("Pages processed: 10 of 10");
    await pass(2500);
    const asked = api.readingRequests;
    emit(11);
    await pass(500);
    expect(api.readingRequests).toBe(asked);
  });
});
