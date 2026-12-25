// Screen 08 when some pages were never read (U-015): they are named, with a way to read them.
import { screen, waitFor } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import type { Schemas } from "../../foundation/platform-client";
import { http, json, server, signedIn } from "../../test/api";
import { launchPack } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { CASE_ID, missingList, summary, theCase } from "./testData";

const PATH = `/cases/${CASE_ID}/bundle`;

function mock(over: Partial<Schemas["BundleSummary"]>, pressed: string[] = []) {
  signedIn({ pack: launchPack });
  server.use(
    http.get(`/v1/cases/${CASE_ID}`, () => json(theCase())),
    http.get(`/v1/cases/${CASE_ID}/bundle/summary`, () => json({ ...summary(launchPack), ...over })),
    http.get(`/v1/cases/${CASE_ID}/missing-items`, () => json(missingList([]))),
    http.get(`/v1/cases/${CASE_ID}/process`, () => json({ job: null })),
    http.post(`/v1/cases/${CASE_ID}/process`, () => {
      pressed.push("process");
      return json({ job_id: "j1000000-0000-4000-8000-000000000001" }, 202);
    }),
  );
}

describe("Bundle ready with pages not yet read", () => {
  test("names them and reads them on request", async () => {
    const pressed: string[] = [];
    mock({ unread_pages: [3, 5, 9], processing: false } as Partial<Schemas["BundleSummary"]>, pressed);
    const { user } = renderAt(PATH);
    expect(await screen.findByText("3 pages have not been read yet: pages 3, 5 and 9.")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Read these pages" }));
    await waitFor(() => expect(pressed).toEqual(["process"]));
  });

  test("says they are being read while the work runs, and links to it", async () => {
    mock({ unread_pages: [3], processing: true } as Partial<Schemas["BundleSummary"]>);
    renderAt(PATH);
    expect(await screen.findByRole("link", { name: "See how it's going" })).toHaveAttribute("href", `/cases/${CASE_ID}/preparing`);
    expect(screen.queryByRole("button", { name: "Read these pages" })).toBeNull();
  });

  test("copies set aside are never called missed, and can still be read (WRONG-008)", async () => {
    const pressed: string[] = [];
    mock({ duplicates: 18, unread_pages: [], unread_copies: 18, processing: false } as Partial<Schemas["BundleSummary"]>, pressed);
    const { user } = renderAt(PATH);
    expect(await screen.findByText(/^18 of the copies we set aside have not been read/)).toBeVisible();
    expect(screen.queryByText(/Reading stopped/)).toBeNull();
    await user.click(screen.getByRole("button", { name: "Read the copies" }));
    await waitFor(() => expect(pressed).toEqual(["process"]));
  });

  test("with no pages and nothing running, offers to start rather than a screen that sends you back", async () => {
    const pressed: string[] = [];
    mock({ pages: 0, processing: false, unread_pages: [] } as Partial<Schemas["BundleSummary"]>, pressed);
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: "Start preparing again" }));
    await waitFor(() => expect(pressed).toEqual(["process"]));
    expect(screen.queryByRole("link", { name: "See how it's going" })).toBeNull();
  });
});
