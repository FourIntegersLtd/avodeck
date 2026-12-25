// Screen 08 names the pages we listed no facts from (N-001): a page that failed must not look like an empty one.
import { screen } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import type { Schemas } from "../../foundation/platform-client";
import { http, json, server, signedIn } from "../../test/api";
import { launchPack } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { CASE_ID, missingList, summary, theCase } from "./testData";

const PATH = `/cases/${CASE_ID}/bundle`;

function mock(noFacts: Schemas["NoFacts"]) {
  signedIn({ pack: launchPack });
  server.use(
    http.get(`/v1/cases/${CASE_ID}`, () => json(theCase())),
    http.get(`/v1/cases/${CASE_ID}/bundle/summary`, () => json({ ...summary(launchPack), no_facts: noFacts })),
    http.get(`/v1/cases/${CASE_ID}/missing-items`, () => json(missingList([]))),
    http.get(`/v1/cases/${CASE_ID}/process`, () => json({ job: null })),
  );
}

describe("Bundle ready with pages that gave no facts", () => {
  test("says how many, links each page and tells a failed read from nothing found", async () => {
    mock({ count: 3, pages: [2, 3, 9], failed_pages: [3], empty_pages: [2, 9] });
    renderAt(PATH);
    expect(await screen.findByText("We listed no facts from 3 pages. Read these yourself.")).toBeVisible();
    expect(screen.getByText("We couldn't read these properly:")).toBeVisible();
    expect(screen.getByText("We found nothing to list on these:")).toBeVisible();
    for (const n of [2, 3, 9]) {
      expect(screen.getByRole("link", { name: `Page ${n}` })).toHaveAttribute("href", `/cases/${CASE_ID}/read/${n}`);
    }
  });

  test("one page", async () => {
    mock({ count: 1, pages: [4], failed_pages: [4], empty_pages: [] });
    renderAt(PATH);
    expect(await screen.findByText("We listed no facts from 1 page. Read it yourself.")).toBeVisible();
    expect(screen.queryByText("We found nothing to list on these:")).toBeNull();
  });

  test("says nothing when every page gave facts", async () => {
    mock({ count: 0, pages: [], failed_pages: [], empty_pages: [] });
    renderAt(PATH);
    await screen.findByRole("heading", { name: "Your bundle is ready" });
    expect(screen.queryByText(/We listed no facts/)).toBeNull();
  });
});
