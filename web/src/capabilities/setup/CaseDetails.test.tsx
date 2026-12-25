// S04 case details is one form with one save button (decision 0046): what the letter says is filled in and marked,
// saved values stay on screen, and a refused save names the box.
import { screen, waitFor, within } from "@testing-library/react";
import { expect, test } from "vitest";
import { t } from "../../foundation/i18n";
import { apiError, http, HttpResponse, json, server } from "../../test/api";
import { CASE_A } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { caseItem, inCase, jurisdiction } from "./testing";

const IV = "b1111111-1111-4111-8111-111111111111";
const SUGGESTION = "d1000000-1111-4111-8111-111111111111";

function open(opts: { due?: string | null; suggestions?: { field: string; value: string }[]; sent?: Record<string, unknown[]> } = {}) {
  inCase("launch");
  const sent = opts.sent ?? {};
  const record = (key: string, body: unknown) => (sent[key] ??= []).push(body);
  server.use(
    http.get("/v1/cases/:caseId", () => HttpResponse.json(caseItem("launch", { due_date: opts.due ?? null }), { headers: { etag: '"3"' } })),
    http.get("/v1/cases/:caseId/instructions", () => json([])),
    http.get("/v1/cases/:caseId/parties", () => json([])),
    http.get("/v1/cases/:caseId/instructing-parties", () => json({ current: [], history: [], joint: false })),
    http.get("/v1/cases/:caseId/prefill", () =>
      json({
        reading: false,
        rejected: 0,
        suggestions: (opts.suggestions ?? []).map((s) => ({ ...s, id: SUGGESTION, status: "suggested", word_ids: ["p1-w4"], decided_at: null, instruction_version_id: IV })),
      }),
    ),
    http.patch("/v1/cases/:caseId/prefill/:id", async ({ request }) => {
      record("decision", await request.json());
      return json({});
    }),
    http.patch("/v1/cases/:caseId", async ({ request }) => {
      record("case", await request.json());
      return HttpResponse.json(caseItem("launch"), { headers: { etag: '"4"' } });
    }),
    http.post("/v1/cases/:caseId/instructing-parties", async ({ request }) => {
      record("instructing", await request.json());
      return json({}, 201);
    }),
    http.post("/v1/cases/:caseId/parties", async ({ request }) => {
      record("party", await request.json());
      return json({}, 201);
    }),
  );
  return { ...renderAt(`/cases/${CASE_A}/details`), sent };
}

const region = () => screen.findByRole("region", { name: "Here's what we read in the letter" });
const save = (user: ReturnType<typeof renderAt>["user"]) => user.click(screen.getByRole("button", { name: "Save case details" }));

test("the page has one save button and what the letter says is filled in and marked", async () => {
  open({ suggestions: [{ field: "due_date", value: "2027-03-01" }] });
  const due = await within(await region()).findByLabelText("When is your report due?");
  await waitFor(() => expect(due).toHaveValue("2027-03-01"));
  expect(due).toHaveAccessibleDescription(/From the letter/);
  for (const name of ["Use this", "Not this", "Add", "Save", "Save what you were told"]) expect(screen.queryByRole("button", { name })).toBeNull();
});

test("saving keeps the suggestion as accepted, and the value stays on screen", async () => {
  const { user, sent } = open({ suggestions: [{ field: "due_date", value: "2027-03-01" }] });
  const due = await screen.findByLabelText("When is your report due?");
  await waitFor(() => expect(due).toHaveValue("2027-03-01"));
  await save(user);
  await waitFor(() => expect(sent.decision).toEqual([{ decision: "accepted" }]));
  expect(sent.case![0]).toMatchObject({ due_date: "2027-03-01" });
  expect(await screen.findByText("Saved")).toBeInTheDocument();
  expect(due).toHaveValue("2027-03-01");
});

test("a changed suggestion is dismissed, and the difference from the letter is said in words", async () => {
  const { user, sent } = open({ suggestions: [{ field: "due_date", value: "2027-03-01" }] });
  const due = await screen.findByLabelText("When is your report due?");
  await waitFor(() => expect(due).toHaveValue("2027-03-01"));
  await user.clear(due);
  await user.type(due, "2027-04-02");
  expect(due).toHaveAccessibleDescription(/The letter says 1 March 2027\./);
  await save(user);
  await waitFor(() => expect(sent.decision).toEqual([{ decision: "dismissed" }]));
});

test("a due date that has passed is flagged", async () => {
  open({ due: "2025-12-04" });
  const due = await screen.findByLabelText("When is your report due?");
  expect(due).toHaveAccessibleDescription(/This date has passed\./);
});

test("who instructed you is saved with their email, and the other side with the same button", async () => {
  const { user, sent } = open();
  const who = await screen.findByRole("region", { name: "Who instructed you?" });
  await user.type(within(who).getByLabelText("Name of the person who instructed you"), "Ms Rees");
  await user.type(within(who).getByLabelText("Firm or organisation"), "Rees & Co");
  await user.type(within(who).getByLabelText("Their email address (optional)"), "rees@example.test");
  await user.type(within(screen.getByRole("region", { name: "The other side" })).getByRole("textbox"), "Dr P");
  await save(user);
  await waitFor(() => expect(sent.instructing).toEqual([{ type_key: "lawyer", name: "Ms Rees", firm: "Rees & Co", email: "rees@example.test" }]));
  await waitFor(() => expect(sent.party).toEqual([{ role_key: "other_side", name: "Dr P" }]));
});

test("a half-filled person is said beside the empty box and nothing is sent for them", async () => {
  const { user, sent } = open();
  await user.type(await screen.findByLabelText("Their email address (optional)"), "rees@example.test");
  await save(user);
  const who = screen.getByRole("region", { name: "Who instructed you?" });
  expect(within(who).getByLabelText("Name of the person who instructed you", { selector: "input" })).toHaveAttribute("aria-invalid", "true");
  expect(screen.getByText(t("errors.check_fields"))).toBeInTheDocument();
  expect(sent.instructing).toBeUndefined();
});

test("a refused save names the box and keeps what was typed", async () => {
  const { user } = open();
  server.use(http.patch("/v1/cases/:caseId", () => apiError(422, "invalid", { fields: ["body.due_date"] })));
  const due = await screen.findByLabelText("When is your report due?");
  await user.type(due, "2027-04-02");
  await save(user);
  await waitFor(() => expect(due).toHaveAttribute("aria-invalid", "true"));
  expect(due).toHaveValue("2027-04-02");
  expect(screen.getByText(t("errors.check_fields"))).toBeInTheDocument();
});

test("a suggestion from the letter sends nothing until the case details are saved", async () => {
  const { sent } = open({ suggestions: [{ field: "due_date", value: "2027-03-01" }] });
  const due = await screen.findByLabelText("When is your report due?");
  await waitFor(() => expect(due).toHaveValue("2027-03-01"));
  expect(sent).toEqual({});
});

test("a suggestion never replaces a saved value, and saving records it as dismissed", async () => {
  const { user, sent } = open({ due: "2027-01-05", suggestions: [{ field: "due_date", value: "2027-03-01" }] });
  const due = await screen.findByLabelText("When is your report due?");
  await waitFor(() => expect(due).toHaveAccessibleDescription(/The letter says 1 March 2027\./));
  expect(due).toHaveValue("2027-01-05");
  await save(user);
  await waitFor(() => expect(sent.decision).toEqual([{ decision: "dismissed" }]));
  expect(sent.case).toBeUndefined();
});

test("the same-person box names the number with the pack's own words", async () => {
  open();
  const place = jurisdiction("launch");
  server.use(http.get("/v1/jurisdictions/:code", () => json({ ...place, vocabulary: { ...place.vocabulary, subject_identifier: "zz-number" } })));
  expect(await screen.findByLabelText("Their zz-number")).toBeInTheDocument();
});
