// Page states and the expert's own record of them (ADR 0050, flag PIPELINE_PROGRESSIVE_READY): the exact words for
// each state, the counts, late facts, choices on a fact, parts of a page, and "Page image checked by you".
import { screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, test } from "vitest";
import type { Schemas } from "../../foundation/platform-client";
import { launchPack } from "../../test/fixtures";
import { axeViolations, renderAt } from "../../test/render";
import { CASE_ID, fact } from "./testData";
import { mockReader, stubPagePictures } from "./testing";
import "./index";

const PATH = `/cases/${CASE_ID}/read/118`;

type PageStateName = Schemas["ReadingStatePage"]["state"];
const reading = (state: PageStateName, over: Partial<Schemas["ReadingState"]> = {}, checked = false): Schemas["ReadingState"] => ({
  enabled: true, total: 4000, processed: 3900, pages_with_facts: 980, complete: true,
  pages: [{ page_no: 118, state, checked_by_you: checked }],
  ...over,
});

beforeEach(stubPagePictures);

describe("page states", () => {
  test.each([
    ["cut", "Waiting to be processed"],
    ["words_available", "Text found; facts still to come"],
    ["failed", "Could not be processed automatically. Please check this page yourself"],
  ] as const)("a %s page says so, and can still be marked as read", async (state, words) => {
    mockReader(launchPack, { readingState: reading(state) });
    renderAt(PATH);
    expect(await screen.findByText(words)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "I've read this page" })).toBeEnabled();
  });

  test.each(["extracted", "checked"] as const)("a %s page shows nothing extra", async (state) => {
    mockReader(launchPack, { readingState: reading(state) });
    renderAt(PATH);
    await screen.findByText("Pages processed: 3,900 of 4,000");
    expect(screen.queryByText(/Waiting to be processed|Text found|Could not be processed/)).not.toBeInTheDocument();
  });

  test("the counts", async () => {
    mockReader(launchPack, { readingState: reading("checked"), progress: { read: 1240, total: 4000, seconds_left: 60 } });
    renderAt(PATH);
    expect(await screen.findByText("Pages you've read: 1,240 of 4,000")).toBeInTheDocument();
    expect(screen.getByText("Pages processed: 3,900 of 4,000")).toBeInTheDocument();
    expect(screen.getByText("Facts found on 980 pages")).toBeInTheDocument();
  });

  test("switched off, nothing is added", async () => {
    const api = mockReader(launchPack, { alreadyRead: true });
    renderAt(PATH);
    await screen.findByRole("list", { name: "What we found on this page" });
    expect(screen.queryByText(/Pages processed/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "I looked at the page picture myself" })).not.toBeInTheDocument();
    expect(api.reviewRequests).toBe(0);
  });

  test("nothing about the page is asked for before it is read", async () => {
    const api = mockReader(launchPack, { readingState: reading("checked") });
    renderAt(PATH);
    await screen.findByText("Pages processed: 3,900 of 4,000");
    expect(api.reviewRequests).toBe(0);
  });
});

const open = (over: Partial<Schemas["PageReviewOut"]>) => ({ alreadyRead: true, readingState: reading("checked"), review: over });

describe("what the expert records", () => {
  test("new information is acknowledged with the result the expert saw, by keyboard", async () => {
    const api = mockReader(launchPack, open({ new_information: true, late_facts: [fact(1).id] }));
    const { user, container } = renderAt(PATH);
    expect(await screen.findByText("New information found since you read this page. Please check it before using it")).toBeInTheDocument();
    expect(await axeViolations(container)).toEqual([]);
    screen.getByRole("button", { name: "I've checked it" }).focus();
    await user.keyboard("{Enter}");
    await waitFor(() => expect(api.reviewPosts).toEqual([{ path: "pages/118/late-facts/acknowledge", body: { result_hash: "a".repeat(64) } }]));
  });

  test("a 409 loads the page again and says so", async () => {
    const api = mockReader(launchPack, { ...open({ new_information: true }), reviewRefused: { status: 409, code: "changed" } });
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: "I've checked it" }));
    expect(await screen.findByText("This page changed while you were looking at it, so we've loaded it again. Check it and try again.")).toBeInTheDocument();
    await waitFor(() => expect(api.reviewRequests).toBeGreaterThan(1));
    expect(api.factRequests).toBeGreaterThan(1);
  });

  test("two readings are both shown, and the expert chooses", async () => {
    const f = fact(1);
    const api = mockReader(launchPack, {
      ...open({ items: [{ fact_id: f.id, needs: ["conflict"], conflicts: [{ field: "value", first_word_ids: ["w1"], other_word_ids: [["w2"]] }], duplicates: [] }] }),
      facts: [f],
      words: [{ word_id: "w1", text: "7.1", box: null }, { word_id: "w2", text: "1.7", box: null }],
    });
    const { user } = renderAt(PATH);
    expect(await screen.findByRole("button", { name: "Keep “7.1”" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Keep “1.7”" }));
    await waitFor(() => expect(api.reviewPosts[0]).toEqual({
      path: `facts/${f.id}/resolve`,
      body: { result_hash: "a".repeat(64), item: "conflict", field: "value", choice: "keep_other", word_ids: ["w2"] },
    }));
  });

  test("a possible duplicate on an unread page says to read it first", async () => {
    const f = fact(1);
    mockReader(launchPack, { ...open({ items: [{ fact_id: f.id, needs: ["possible_duplicate"], conflicts: [], duplicates: [{ fact_id: null, page_no: null }] }] }), facts: [f] });
    renderAt(PATH);
    expect(await screen.findByText("This may repeat something on a page you haven't read yet. Read that page first.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Both stand" })).not.toBeInTheDocument();
  });

  test("a part of the page is settled", async () => {
    const api = mockReader(launchPack, {
      ...open({ regions: [{ id: "r1", word_ids: ["w1"], reason: "not_asked", disposition: null }] }),
      words: [{ word_id: "w1", text: "scrawl", box: null }],
    });
    const { user } = renderAt(PATH);
    const parts = await screen.findByRole("region", { name: "Parts of this page to check yourself" });
    await user.click(within(parts).getByRole("button", { name: "Nothing to record there" }));
    await waitFor(() => expect(api.reviewPosts[0]?.body).toEqual({ result_hash: "a".repeat(64), disposition: "no_fact" }));
  });

  test("the expert records their own look at the page picture", async () => {
    const api = mockReader(launchPack, open({}));
    const { user, container } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: "I looked at the page picture myself" }));
    await user.click(screen.getByRole("radio", { name: "I could read part of it" }));
    await user.type(screen.getByRole("textbox", { name: "Anything you could not make out (optional)" }), "Foot cut off");
    expect(await axeViolations(container)).toEqual([]);
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(api.reviewPosts).toEqual([
      { path: "pages/118/own-eyes", body: { result_hash: "a".repeat(64), outcome: "partly_legible", limitation: "Foot cut off" } },
    ]));
  });

  test("a page the expert checked says so", async () => {
    mockReader(launchPack, { readingState: reading("failed", {}, true) });
    renderAt(PATH);
    expect(await screen.findByText("Page image checked by you")).toBeInTheDocument();
  });

  test("a refused check of a fact on a page that changed again says why", async () => {
    const api = mockReader(launchPack, open({}));
    api.verifyStatus = 409;
    api.verifyCode = "new_information";
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: "Correct" }));
    expect(await screen.findByText("New information found since you read this page. Please check it before using it")).toBeInTheDocument();
  });
});
