// A refused signing of a supplementary report or a set of answers says why, and which pages (ADR 0050 section 4).
import { screen } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { apiError, http, json, server } from "../../test/api";
import { CASE_A } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { AFTER_MESSAGES as M } from "./words";
import { change, serve, V2 } from "./testing";

const supplementary = { id: V2, display_name: "Supplementary 1", status: "draft", version_no: 2, locked_at: null, prev_version_id: "v1", sha256: null };

const SCREENS = {
  supplementary: async (extra: Record<string, unknown>, code: string) => {
    serve("launch", { changes: [change()] });
    server.use(
      http.get("/v1/cases/:caseId/report-changes", () => json({ changes: [change()], supplementary } as never)),
      http.post("/v1/cases/:caseId/report/versions/:v/sign", () => apiError(409, code, extra)),
    );
    const { user } = renderAt(`/cases/${CASE_A}/correct-report`);
    await user.click(await screen.findByRole("checkbox", { name: M["after_serving.change.confirm"]! }));
    await user.click(screen.getByRole("button", { name: M["after_serving.change.sign"]! }));
  },
  answers: async (extra: Record<string, unknown>, code: string) => {
    serve("launch");
    server.use(http.post("/v1/cases/:caseId/written-questions/answers/sign", () => apiError(409, code, extra)));
    const { user } = renderAt(`/cases/${CASE_A}/written-questions`);
    await user.click(await screen.findByRole("button", { name: M["after_serving.questions.sign_open"]! }));
    await user.click(await screen.findByRole("checkbox", { name: M["after_serving.questions.confirm"]! }));
    await user.click(screen.getByRole("button", { name: M["after_serving.questions.sign"]! }));
  },
};

describe.each(Object.keys(SCREENS) as Array<keyof typeof SCREENS>)("signing the %s", (name) => {
  test("not_signable names the pages and says what to do for each reason", async () => {
    await SCREENS[name]({ open: [
      { code: "processing_incomplete", count: 2, pages: [4, 11] },
      { code: "failed_page_cited", count: 1, pages: [7] },
      { code: "region_undecided", count: 3, pages: [9] },
    ] }, "not_signable");
    expect(await screen.findByText("This has not been signed.")).toBeInTheDocument();
    expect(screen.getByText("Pages 4 and 11 are still being processed. Please wait, then sign again.")).toBeInTheDocument();
    expect(screen.getByText("Page 7 could not be processed automatically. Have it read again, or take the citation out.")).toBeInTheDocument();
    expect(screen.getByText("Page 9 has parts for you to check yourself. Open it, deal with them, then sign again.")).toBeInTheDocument();
  });

  test("not_signable says what is still open on each page", async () => {
    await SCREENS[name]({ open: [
      { code: "open_conflict", count: 1, pages: [2] },
      { code: "open_duplicate", count: 2, pages: [3, 5] },
      { code: "open_incomplete", count: 1, pages: [6] },
      { code: "late_facts_unacknowledged", count: 1, pages: [8] },
    ] }, "not_signable");
    expect(await screen.findByText("Page 2 has two readings that disagree. Open it and choose, then sign again.")).toBeInTheDocument();
    expect(screen.getByText("Pages 3 and 5 may record the same thing twice. Open them and check, then sign again.")).toBeInTheDocument();
    expect(screen.getByText("Page 6 has a fact with something missing. Open it and check, then sign again.")).toBeInTheDocument();
    expect(screen.getByText("New information was found on page 8 since you read it. Open it and check, then sign again.")).toBeInTheDocument();
  });

  test("citation_problems says a cited fact no longer stands", async () => {
    await SCREENS[name]({}, "citation_problems");
    expect(await screen.findByText("A fact you cite has changed, been rejected or is on a page you have set aside, so this has not been signed. Check your citations, then sign again.")).toBeInTheDocument();
  });
});
