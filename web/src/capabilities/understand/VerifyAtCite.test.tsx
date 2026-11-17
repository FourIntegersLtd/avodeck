// Flag `verify_at_cite` (decision 0039), slice D: a finding the expert has not checked yet is marked "Not checked yet"
// on the timeline (board card, list row, side panel) and in the one-consultation view. The mark follows the API's
// `checked`, never the browser's own guess; what is listed does not change. Flag off, or unreadable: as today.
import { screen, within } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { apiError, http, json, server } from "../../test/api";
import { CASE_A } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { consultation, entry, event, FACT_1, FACT_2, FACT_3, inCase, overview, timeline } from "./testing";

const MARK = "Not checked yet";

function flags(on: boolean | "error") {
  server.use(http.get("/v1/feature-flags", () => (on === "error" ? apiError(500, "internal") : json({ flags: { verify_at_cite: on } }))));
}

/** One checked entry, one still suggested (the API says unchecked), and one whose status reads suggested but the API says checked. */
const body = () =>
  timeline({
    lanes: [
      {
        key: "lane_one",
        label: "Lane one words",
        events: [
          event({ checked: true }),
          event({ fact_id: FACT_2, kind: "result", page_no: 214, event_date: "2024-02-19", status: "suggested", checked: false }),
          event({ fact_id: FACT_3, kind: "letter", page_no: 301, event_date: "2024-03-20", status: "suggested", checked: true }),
        ],
      },
    ],
  });

function serve() {
  server.use(
    http.get("/v1/cases/:caseId/timeline", () => json(body())),
    http.get("/v1/cases/:caseId/timeline/overview", () => json(overview())),
  );
}

describe("the timeline", () => {
  test("flag on: the list marks only the entry the API says is not checked, in words", async () => {
    inCase("launch");
    flags(true);
    serve();
    const { user } = renderAt(`/cases/${CASE_A}/timeline`);
    await user.click(await screen.findByRole("button", { name: "List" }));
    const list = await screen.findByTestId("timeline-chronology");
    expect(await within(list).findAllByText(MARK)).toHaveLength(1);
    const row = within(list).getByRole("button", { name: /Result · 19 February 2024/ });
    expect(within(row).getByText(MARK)).toBeVisible();
  });

  test("flag on: the board card and the side panel carry the mark too", async () => {
    inCase("launch");
    flags(true);
    serve();
    const { user } = renderAt(`/cases/${CASE_A}/timeline`);
    const card = await screen.findByRole("button", { name: /Result · 19 February 2024/ });
    expect(await within(card).findByText(MARK)).toBeVisible();
    await user.click(card);
    const panel = await screen.findByRole("complementary", { name: "The entry you opened" });
    expect(within(panel).getAllByText(MARK).length).toBeGreaterThan(0);
  });

  test.each([[false], ["error" as const]])("flag %s: nothing is marked and the list is the same", async (on) => {
    inCase("launch");
    flags(on);
    serve();
    const { user } = renderAt(`/cases/${CASE_A}/timeline`);
    await user.click(await screen.findByRole("button", { name: "List" }));
    const list = await screen.findByTestId("timeline-chronology");
    expect(within(list).getAllByRole("button")).toHaveLength(3);
    expect(screen.queryByText(MARK)).toBeNull();
  });
});

describe("one consultation", () => {
  const serveConsultation = () =>
    server.use(
      http.get("/v1/cases/:caseId/consultations/:factId", () =>
        json(consultation({ visible: [entry({ checked: true }), entry({ fact_id: FACT_3, kind: "letter", page_no: 301, status: "suggested", checked: false })] })),
      ),
      http.get("/v1/cases/:caseId/consultations/:factId/later-notes", () => json({ notes: [] })),
      http.get("/v1/cases/:caseId/comments", () => json({ comments: [] })),
    );

  test("flag on: an entry the API says is not checked is marked, a checked one is not", async () => {
    inCase("launch");
    flags(true);
    serveConsultation();
    renderAt(`/cases/${CASE_A}/consultation/${FACT_1}`);
    expect(await screen.findAllByText(MARK)).toHaveLength(1);
  });

  test("flag off: no mark", async () => {
    inCase("launch");
    flags(false);
    serveConsultation();
    renderAt(`/cases/${CASE_A}/consultation/${FACT_1}`);
    await screen.findAllByText(/Hb 98, ferritin 9/);
    expect(screen.queryByText(MARK)).toBeNull();
  });
});
