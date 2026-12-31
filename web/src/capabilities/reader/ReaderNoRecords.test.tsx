// Screen 09, N-047: a case with no records says to add them, not that something failed.
import { screen } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import { forgetPages } from "../../foundation/lib/pageImageCache";
import { apiError, http, json, server } from "../../test/api";
import { launchPack } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { CASE_ID, EXPERT_ACTIONS, theCase } from "./testData";
import { mockReader } from "./testing";
import "./index";
import "../pipeline";

beforeEach(() => {
  forgetPages();
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:page"), revokeObjectURL: vi.fn() }));
});

function noPages(documents: object[]) {
  const api = mockReader(launchPack, { progress: { read: 0, total: 0, seconds_left: 0 } });
  server.use(
    http.get("/v1/cases/:caseId", () => json(theCase({ allowed_actions: [...EXPERT_ACTIONS, "case.upload"] }))),
    http.get("/v1/cases/:caseId/pages", () => json({ pages: [], total: 0 })),
    http.get("/v1/cases/:caseId/pages/:n", () => apiError(404, "not_found")),
    http.get("/v1/cases/:caseId/bundle/summary", () => json({ pages: 0, documents })),
  );
  return api;
}

test.each([`/cases/${CASE_ID}/read`, `/cases/${CASE_ID}/read/1`])("with no records, %s says to add them and has the button", async (at) => {
  const api = noPages([]);
  renderAt(at);
  expect(await screen.findByRole("heading", { name: "Add the records first" })).toBeVisible();
  expect(screen.getByRole("link", { name: "Add the patient's records" })).toHaveAttribute("href", `/cases/${CASE_ID}/papers/add`);
  expect(screen.queryByText(/We couldn't load this/)).not.toBeInTheDocument();
  expect(api.factRequests).toBe(0);
});

test("records that are not yet pages are not asked for again", async () => {
  noPages([{ id: "d1", kind: "records", filename: "notes.pdf", part_of: null, unreadable_reason: null }]);
  renderAt(`/cases/${CASE_ID}/read/1`);
  expect(await screen.findByRole("heading", { name: "There are no pages to read yet." })).toBeVisible();
  expect(screen.queryByText("Add the records first")).not.toBeInTheDocument();
});
