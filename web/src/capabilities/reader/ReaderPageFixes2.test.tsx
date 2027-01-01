// Second round of review findings on page states (ADR 0050): the Unsorted pile keeps up, a refusal is still said when
// what was pressed has gone, and a possible repeat with no other fact named can still be answered.
import { act, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, test } from "vitest";
import type { Schemas } from "../../foundation/platform-client";
import { FakeEventSource, liveJob } from "../../test/eventSource";
import { launchPack } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { CASE_ID, fact } from "./testData";
import { mockReader, stubPagePictures, type ReaderOpts } from "./testing";
import "./index";

const PATH = `/cases/${CASE_ID}/read/118`;
const reading = (over: Partial<Schemas["ReadingState"]> = {}): Schemas["ReadingState"] => ({
  enabled: true, total: 3, processed: 3, pages_with_facts: 0, complete: true, unsorted_pages: [],
  pages: [{ page_no: 118, state: "checked", checked_by_you: false }],
  ...over,
});
const f = fact(1);

beforeEach(stubPagePictures);

describe("the Unsorted pile", () => {
  test("is refreshed when the piles are", async () => {
    const api = mockReader(launchPack, { flags: { focus_filter: true }, readingState: reading({ unsorted_pages: [2, 3] }) });
    renderAt(`/cases/${CASE_ID}/read/reading-order`);
    const pile = await screen.findByRole("region", { name: "Unsorted" });
    expect(within(pile).getAllByRole("link")).toHaveLength(2);
    await waitFor(() => expect(FakeEventSource.open().length).toBeGreaterThan(0));
    api.readingState = reading({ unsorted_pages: [3] });
    act(() => FakeEventSource.open()[0]!.emitJobs([liveJob({ status: "running" })]));
    act(() => FakeEventSource.open()[0]!.emitJobs([liveJob({ status: "done" })]));
    await waitFor(() => expect(within(screen.getByRole("region", { name: "Unsorted" })).getAllByRole("link")).toHaveLength(1), { timeout: 4000 });
  });
});

describe("what the expert is told", () => {
  test("a refusal is still said when the thing pressed has gone from the page", async () => {
    const review: Partial<Schemas["PageReviewOut"]> = { items: [{ fact_id: f.id, needs: ["incomplete"], conflicts: [], duplicates: [] }] };
    const opts: ReaderOpts = { alreadyRead: true, readingState: reading(), review, facts: [f], reviewRefused: { status: 409, code: "changed" } };
    mockReader(launchPack, opts);
    const { user } = renderAt(PATH);
    const button = await screen.findByRole("button", { name: "Keep it as it is" });
    review.items = [];
    await user.click(button);
    await waitFor(() => expect(screen.queryByRole("button", { name: "Keep it as it is" })).not.toBeInTheDocument());
    expect(screen.getByText(/This page changed while you were looking at it/)).toBeInTheDocument();
  });

  test("a refusal is still said when the fact now only waits for the new information to be checked", async () => {
    const review: Partial<Schemas["PageReviewOut"]> = { items: [{ fact_id: f.id, needs: ["incomplete"], conflicts: [], duplicates: [] }] };
    mockReader(launchPack, { alreadyRead: true, readingState: reading(), review, facts: [f], reviewRefused: { status: 409, code: "changed" } });
    const { user } = renderAt(PATH);
    const button = await screen.findByRole("button", { name: "Keep it as it is" });
    Object.assign(review, { items: [], new_information: true, late_facts: [f.id] });
    await user.click(button);
    await screen.findByText(/This is new since you read the page/);
    expect(screen.getByText(/This page changed while you were looking at it/)).toBeInTheDocument();
  });

  test("a possible repeat with no other fact named can still be answered", async () => {
    const api = mockReader(launchPack, { alreadyRead: true, readingState: reading(), facts: [f], review: { items: [{ fact_id: f.id, needs: ["possible_duplicate"], conflicts: [], duplicates: [] }] } });
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: "Keep it as it is" }));
    await waitFor(() => expect(api.reviewPosts[0]?.body).toEqual({ result_hash: "a".repeat(64), item: "possible_duplicate", choice: "both_stand" }));
  });
});
