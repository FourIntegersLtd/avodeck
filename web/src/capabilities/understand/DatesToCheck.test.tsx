// Wherever a date the software was not sure of is printed, the screen says to check it on the page.
import { screen, waitFor, within } from "@testing-library/react";
import { expect, test } from "vitest";
import { http, HttpResponse, json, server } from "../../test/api";
import { CASE_A } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { chipLeft, MARKED_CHIP } from "./boardGeometry";
import { consultation, entry, event, FACT_1, FACT_2, FACT_3, finding, inCase, link, overview, timeline } from "./testing";

const CHECK = "Please check this date on the page";

test("the consultation view says so on the heading, the entries and the later notes", async () => {
  inCase("launch");
  server.use(
    http.get("/v1/cases/:caseId/consultations/:factId", () =>
      json(consultation({ entry: entry({ date_to_check: true }), visible: [entry({ fact_id: FACT_2, date_to_check: true })], unknown: [], later: [] })),
    ),
    http.get("/v1/cases/:caseId/consultations/:factId/later-notes", () =>
      json({ notes: [{ fact_id: FACT_3, kind: "consultation", page_no: 131, event_date: "2024-08-08", available_at: "2024-08-09", has_note: false, date_to_check: true }] }),
    ),
    http.get("/v1/cases/:caseId/pages/:pageNo/image", () => new HttpResponse(new Uint8Array([137]), { headers: { "content-type": "image/png" } })),
    http.get("/v1/cases/:caseId/comments", () => json({ comments: [] })),
  );
  renderAt(`/cases/${CASE_A}/consultation/${FACT_1}`);
  await screen.findByRole("region", { name: "What was in the record that day" });
  expect((await screen.findAllByText(CHECK, { exact: false })).length).toBeGreaterThanOrEqual(3);
});

test("things to look at and the links say so", async () => {
  inCase("launch");
  const unsure = finding();
  unsure.evidence = unsure.evidence.map((e, i) => ({ ...e, date_to_check: i === 0 }));
  server.use(
    http.get("/v1/cases/:caseId/findings", () => json({ findings: [unsure] })),
    http.get("/v1/me/checks", () => json({ checks: [] })),
    http.get("/v1/cases/:caseId/fact-links", () => json({ links: [link({ date_to_check: true })] })),
    http.get("/v1/cases/:caseId/timeline", () => json(timeline())),
  );
  renderAt(`/cases/${CASE_A}/things-to-look-at`);
  const links = await screen.findByRole("region", { name: "Links to the questions" });
  expect(await within(links).findByText(CHECK, { exact: false })).toBeInTheDocument(); // the links are folded away
  expect(screen.getAllByText(CHECK, { exact: false })).toHaveLength(2);
});

test("the timeline's list and side panel say so of a suggestion, not of a checked entry", async () => {
  inCase("launch");
  const events = [
    event({ fact_id: FACT_1, status: "suggested", checked: false, date_basis: "please_check", summary: "unsure one" }),
    event({ fact_id: FACT_2, status: "verified", date_basis: "please_check", summary: "checked one" }),
  ];
  server.use(http.get("/v1/cases/:caseId/timeline", () => json(timeline({ lanes: [{ key: "lane_0", label: "Lane one words", grouped_by_day: false, events }] }))));
  renderAt(`/cases/${CASE_A}/timeline?view=list`);
  await screen.findByText(/unsure one/);
  expect(screen.getAllByText(CHECK, { exact: false })).toHaveLength(1);
});

const unsure = (over = {}) => event({ fact_id: FACT_1, status: "suggested", checked: false, date_basis: "please_check", summary: "unsure one", ...over });
const lane = (events: ReturnType<typeof event>[]) => [{ key: "lane_0", label: "Lane one words", grouped_by_day: false, events }];

test("an unplaced entry says so, on screen and to a screen reader", async () => {
  inCase("launch");
  server.use(http.get("/v1/cases/:caseId/timeline", () => json(timeline({ lanes: lane([]), unplaced: [unsure()] }))));
  renderAt(`/cases/${CASE_A}/timeline?view=chart`);
  const apart = await screen.findByRole("region", { name: "Not on a line yet" });
  expect(within(apart).getByText(CHECK)).toBeVisible();
  expect(within(apart).getByRole("button", { name: new RegExp(CHECK) })).toBeInTheDocument();
});

test("the side panel's list of a day's entries says so to a screen reader, and the dates shown above say so", async () => {
  inCase("launch");
  const first = unsure({ fact_id: FACT_3, summary: "first month", event_date: "2024-02-19", available_at: "2024-02-19" });
  const events = [first, unsure(), event({ fact_id: FACT_2, summary: "sure one" })];
  server.use(
    http.get("/v1/cases/:caseId/timeline", () => json(timeline({ lanes: lane(events) }))),
    http.get("/v1/cases/:caseId/timeline/overview", () => json(overview({ first_to_check: true }))),
    http.get("/v1/cases/:caseId/pages/:pageNo/image", () => new HttpResponse(new Uint8Array([137]), { headers: { "content-type": "image/png" } })),
  );
  const { user, container } = renderAt(`/cases/${CASE_A}/timeline?view=chart`);
  await screen.findByRole("region", { name: "Lane one words" });
  await user.click(container.querySelector<HTMLElement>(`.av-story-card[data-facts*="${FACT_1}"]`)!);
  expect(await screen.findByRole("button", { name: new RegExp(`unsure one.*${CHECK}`) })).toBeInTheDocument();
  expect(container.querySelector(".av-story-window__span")?.parentElement?.textContent).toContain(CHECK);
});

test("a timeline card drops its date note once the expert has checked the entry", async () => {
  inCase("launch");
  const events = [
    unsure(),
    event({ fact_id: FACT_2, status: "verified", date_basis: "please_check", summary: "checked one", event_date: "2024-03-01", available_at: "2024-03-01" }),
  ];
  server.use(http.get("/v1/cases/:caseId/timeline", () => json(timeline({ lanes: lane(events) }))));
  const { container } = renderAt(`/cases/${CASE_A}/timeline?view=chart`);
  await screen.findByRole("region", { name: "Lane one words" });
  const card = (id: string) => container.querySelector<HTMLElement>(`.av-story-card[data-facts="${id}"]`)!;
  const NOTE = "We weren't sure of this date, please check it on the page";
  expect(within(card(FACT_1)).getByText(NOTE)).toBeInTheDocument();
  expect(within(card(FACT_2)).queryByText(NOTE)).toBeNull();
});

test("no date note of any kind stays once the entry is checked", async () => {
  inCase("launch");
  const events = [
    event({ fact_id: FACT_1, status: "verified", date_basis: "printed_century", summary: "century" }),
    event({ fact_id: FACT_2, status: "edited", date_basis: "line_above", summary: "above", event_date: "2024-03-01", available_at: "2024-03-01" }),
  ];
  server.use(http.get("/v1/cases/:caseId/timeline", () => json(timeline({ lanes: lane(events) }))));
  const { container } = renderAt(`/cases/${CASE_A}/timeline?view=chart`);
  await screen.findByRole("region", { name: "Lane one words" });
  expect(container.querySelector(".av-story-card__check")).toBeNull();
});

test("the dates shown follow the whole record, not the entries the filter leaves", async () => {
  inCase("launch");
  server.use(
    http.get("/v1/cases/:caseId/timeline", () => json(timeline({ lanes: lane([event({ fact_id: FACT_2 })]) }))),
    http.get("/v1/cases/:caseId/timeline/overview", () => json(overview({ first_to_check: true }))),
  );
  const { container } = renderAt(`/cases/${CASE_A}/timeline?view=chart&status=verified`);
  await screen.findByRole("region", { name: "Lane one words" });
  await waitFor(() => expect(container.querySelector(".av-story-window__span")?.parentElement?.textContent).toContain(CHECK));
});

async function bar(first: string, last: string) {
  inCase("launch");
  const events = [
    unsure({ series_key: "results:1", kind: "result", event_date: first, available_at: first }),
    unsure({ fact_id: FACT_2, series_key: "results:1", kind: "result", event_date: last, available_at: last }),
  ];
  const series = [{ key: "results:1", label: "Hb", first, last, count: 2, fact_ids: [FACT_1, FACT_2] }];
  server.use(http.get("/v1/cases/:caseId/timeline", () => json(timeline({ lanes: [{ ...lane(events)[0]!, series }] }))));
  const { container } = renderAt(`/cases/${CASE_A}/timeline?view=chart`);
  await screen.findByRole("region", { name: "Lane one words" });
  return container.querySelector<HTMLElement>(".av-series-bar")!;
}

test("a wide series bar carries the mark in words, outside the label that is cut off", async () => {
  const wide = await bar("2024-02-19", "2024-05-15");
  expect(within(wide).getByText("Check the date")).not.toHaveClass("av-visually-hidden");
  expect(within(wide).getByText("Check the date").closest(".av-series-bar__label")).toBeNull();
});

test("a narrow series bar shows the small mark alone, and is named the same", async () => {
  const narrow = await bar("2024-05-15", "2024-05-16");
  expect(within(narrow).queryByText("Check the date")).toBeNull();
  expect(narrow.querySelector(".av-story-card__check svg")).not.toBeNull();
  expect(narrow).toHaveAccessibleName(new RegExp(CHECK));
});

test("a counted mark stays inside the right edge, however wide it is", () => {
  expect(chipLeft(990, 1000, false)).toBe(936);
  expect(chipLeft(990, 1000, true)).toBe(1000 - MARKED_CHIP);
  expect(chipLeft(-5, 1000, true)).toBe(0);
});
