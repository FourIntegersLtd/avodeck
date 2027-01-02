// S07 when only the job that works out the pages to read has failed: it offers "Try again", with no list of steps.
import { screen } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { http, json, server, signedIn } from "../../test/api";
import { launchPack } from "../../test/fixtures";
import { axeViolations, renderAt } from "../../test/render";
import { CASE_ID, missingList, processingJob, summary, theCase } from "./testData";

describe.each(["compare_copies", "reconcile_review"])("a failed %s", (kind) => {
  test("shows Try again, which puts it back", async () => {
    signedIn({ pack: launchPack });
    let retries = 0;
    server.use(
      http.get(`/v1/cases/${CASE_ID}`, () => json(theCase())),
      http.get(`/v1/cases/${CASE_ID}/process`, () => json({ job: processingJob({ kind, status: "failed", step: null, pct: 0, eta_seconds: null, error_code: "job_error" }) })),
      http.get(`/v1/cases/${CASE_ID}/bundle/summary`, () => json(summary(launchPack, { pages: 120 }))),
      http.get(`/v1/cases/${CASE_ID}/missing-items`, () => json(missingList([]))),
      http.post(`/v1/cases/${CASE_ID}/process/retry`, () => {
        retries += 1;
        return json({ requeued: 1 });
      }),
    );
    const { container, user } = renderAt(`/cases/${CASE_ID}/preparing`);
    const button = await screen.findByRole("button", { name: "Try again" });
    expect(screen.queryByRole("list", { name: "Steps" })).toBeNull();
    expect(screen.queryByText("Splitting into pages")).toBeNull();
    expect(await axeViolations(container)).toEqual([]);
    await user.click(button);
    expect(retries).toBe(1);
  });
});
