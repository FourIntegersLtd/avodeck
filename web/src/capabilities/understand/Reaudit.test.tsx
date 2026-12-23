// Rows from the 23 Dec 2026 re-audit of the timeline (docs/EXPERIENCE-GAPS.md), asserted as the expert sees them.
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { CASE_A } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { http, json, server } from "../../test/api";
import { consultation, FACT_1, inCase, overview, timeline } from "./testing";

function serve(body = timeline()) {
  const seen: URL[] = [];
  server.use(
    http.get("/v1/cases/:caseId/timeline", ({ request }) => {
      seen.push(new URL(request.url));
      return json(body);
    }),
    http.get("/v1/cases/:caseId/timeline/overview", () => json(overview())),
  );
  return seen;
}

describe("N-007 the chosen day can be cleared", () => {
  test("a button beside the day field takes the day away", async () => {
    inCase("launch");
    const seen = serve();
    const { user } = renderAt(`/cases/${CASE_A}/timeline`);
    fireEvent.click(await screen.findByRole("button", { name: "More" }));
    await user.click(await screen.findByRole("button", { name: /on…$/ }));
    expect(screen.queryByRole("button", { name: "Clear the day" })).not.toBeInTheDocument();
    const field = screen.getByLabelText(/ on$/);
    await user.type(field, "2024-03-01");
    await waitFor(() => expect(seen.at(-1)!.searchParams.get("as_seen_on")).toBe("2024-03-01"));
    await user.click(screen.getByRole("button", { name: "Clear the day" }));
    expect(field).toHaveValue("");
    await waitFor(() => expect(seen.at(-1)!.searchParams.get("as_seen_on")).toBeNull());
  });
});

test("N-009 an entry from someone else's records is not called what the clinician saw", async () => {
  inCase("launch");
  server.use(
    http.get("/v1/cases/:caseId/consultations/:factId", () => json({ ...consultation(), own_record: false, seen_title: null, unseen_title: null })),
    http.get("/v1/cases/:caseId/consultations/:factId/later-notes", () => json({ notes: [] })),
  );
  renderAt(`/cases/${CASE_A}/consultation/${FACT_1}`);
  expect(await screen.findByRole("heading", { name: "What was in the record that day" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^As it stood on / })).toBeInTheDocument();
  expect(screen.queryByText(/Seen on the day/)).not.toBeInTheDocument();
});
