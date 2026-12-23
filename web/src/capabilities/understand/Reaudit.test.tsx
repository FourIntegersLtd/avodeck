// Rows from the 23 Dec 2026 re-audit of the timeline (docs/EXPERIENCE-GAPS.md), asserted as the expert sees them.
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { CASE_A } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { http, json, server } from "../../test/api";
import { consultation, event, EXPERT_ACTIONS, FACT_1, inCase, overview, questions, timeline } from "./testing";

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

describe("N-022 the timeline agrees with itself", () => {
  const withOneUnplaced = () => timeline({ unplaced: [event({ fact_id: "f9999999-9999-4999-8999-999999999999", event_date: null })] });

  test("the chart's foot counts the same entries as its heading, the one without a date too", async () => {
    inCase("launch");
    serve(withOneUnplaced());
    renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    expect(await screen.findByText("3 entries in these dates")).toBeInTheDocument();
    expect(await screen.findByText(/^Showing \d+ of \d+ entries/)).toHaveTextContent("Showing 3 of 3 entries in these dates");
  });

  test("the foot names the button that shows the list", async () => {
    inCase("launch");
    serve();
    renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    expect(await screen.findByText(/^Showing \d/)).toHaveTextContent('choose "See it as a list"');
  });

  test("the question choice offers only the case's current questions", async () => {
    inCase("launch");
    serve();
    const current = questions();
    server.use(
      http.get("/v1/cases/:caseId/questions", ({ request }) => {
        if (new URL(request.url).searchParams.get("answerable") === "true") return json(current);
        const rejected = { ...current.questions[0]!, id: "a5555555-5555-4555-8555-555555555555", number: 5, status: "rejected" as const };
        return json({ ...current, questions: [...current.questions, rejected] });
      }),
    );
    const { user } = renderAt(`/cases/${CASE_A}/timeline`);
    await user.click(await screen.findByRole("button", { name: /^Question/ }));
    const rows = await screen.findAllByRole("menuitemcheckbox", { name: /^Q\d/ });
    expect(rows.map((r) => r.textContent)).toEqual(["Q1", "Q2"]);
  });
});

describe("N-047 the timeline on a case with no records", () => {
  const empty = () =>
    timeline({ lanes: [], unplaced: [], gaps: [], range: null, counts: { checked: 0, please_check: 0, things_to_look: 0, not_linked: 0, undated: 0, total: 0 } });
  const bundle = (documents: unknown[]) => server.use(http.get("/v1/cases/:caseId/bundle/summary", () => json({ pages: 0, documents })));

  test("it says to add the records first, with a button to add them", async () => {
    inCase("launch", [...EXPERT_ACTIONS, "case.upload"]);
    serve(empty());
    bundle([]);
    renderAt(`/cases/${CASE_A}/timeline`);
    expect(await screen.findByRole("heading", { name: "Add the records first" })).toBeInTheDocument();
    expect(screen.getByText("You haven't added the patient's records yet.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Add the patient's records" })).toHaveAttribute("href", expect.stringContaining(CASE_A));
    expect(screen.queryByText(/Nothing matches/)).not.toBeInTheDocument();
  });

  test("with records added and nothing found yet it does not ask for them", async () => {
    inCase("launch", [...EXPERT_ACTIONS, "case.upload"]);
    serve(empty());
    bundle([{ id: "d1111111-1111-4111-8111-111111111111", kind: "records" }]);
    renderAt(`/cases/${CASE_A}/timeline`);
    expect(await screen.findByText(/Nothing matches/)).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Add the records first" })).not.toBeInTheDocument();
  });
});

describe("A-11 the timeline opens on the whole record", () => {
  test("the first answer asked for has no window, and More says Whole record", async () => {
    inCase("launch");
    const seen = serve();
    renderAt(`/cases/${CASE_A}/timeline`);
    fireEvent.click(await screen.findByRole("button", { name: "More" }));
    await screen.findByTestId("timeline-chronology");
    expect(screen.getByRole("button", { name: "Whole record" })).toHaveAttribute("aria-pressed", "true");
    await waitFor(() => expect(seen.length).toBeGreaterThan(0));
    expect(seen.every((u) => !u.searchParams.has("from") && !u.searchParams.has("to"))).toBe(true);
  });

  // A misread date the reader could not make sense of is kept as the entry's words.
  const junk = "1/7/9% 02:10";
  const misread = () => timeline({ unplaced: [event({ fact_id: "f9999999-9999-4999-8999-999999999999", event_date: null, available_at: null, page_no: 301, summary: junk })] });

  test("an entry with no date reads 'No date' on the chart, not the misread date", async () => {
    inCase("launch");
    serve(misread());
    renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    const apart = await screen.findByRole("region", { name: "Not on a line yet" });
    expect(within(apart).getByRole("button")).toHaveTextContent("Consultation · No date");
    expect(apart).not.toHaveTextContent(junk);
  });

  test("nor does its row in the list quote the misread date", async () => {
    inCase("launch");
    serve(misread());
    renderAt(`/cases/${CASE_A}/timeline`);
    const list = await screen.findByTestId("timeline-chronology");
    expect(within(list).getByText(/Consultation · No date/)).toBeInTheDocument();
    expect(list).not.toHaveTextContent(junk);
  });

  // R4-08: words that are a well-formed date are the page's words, in either day and month order.
  test.each(["03/04/2021", "12/31/21 02:10"])("an entry with no date keeps its words %s", async (words) => {
    inCase("launch");
    serve(timeline({ unplaced: [event({ fact_id: "f9999999-9999-4999-8999-999999999999", event_date: null, available_at: null, page_no: 301, summary: words })] }));
    renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    const apart = await screen.findByRole("region", { name: "Not on a line yet" });
    expect(within(apart).getByRole("button")).toHaveTextContent(words);
  });
});
