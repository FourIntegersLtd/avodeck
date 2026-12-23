// S06, seen on the live site: one true message while a letter is being read, a question the expert had typed
// is not silently doubled, and a question the expert added can be deleted and corrected.
import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { http, HttpResponse, json, server } from "../../test/api";
import { CASE_A } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { inCase, question, questions } from "./testing";

type Over = Parameters<typeof questions>[0];

const MINE = "a2222222-2222-4222-8222-222222222222";

function asked(over: Over = {}) {
  inCase("launch");
  server.use(http.get("/v1/cases/:caseId/questions", () => json(questions(over))));
}

const mine = (over = {}) => question({ id: MINE, number: 2, source: "expert", removable: true, source_word_ids: [], para_ref: null, page: null, text_verbatim: "Were the results acted on?", ...over });

describe("the footer and the confirm button agree", () => {
  const confirmed = { questions: [question({ status: "confirmed" })], assumptions: [] };
  const button = () => screen.getByRole("button", { name: "Confirm questions" });

  test("while a letter is being read", async () => {
    asked({ ...confirmed, reading: true, unread: true });
    renderAt(`/cases/${CASE_A}/questions`);
    expect(await screen.findByText(/We're still reading a letter. You can confirm when it has finished./)).toBeInTheDocument();
    expect(button()).toBeDisabled();
    expect(screen.queryByText(/Everything is confirmed/)).not.toBeInTheDocument();
  });

  test("after a reading failed", async () => {
    asked({ ...confirmed, read_failed: true, unread: true, warnings: ["setup.questions.warning.questions_failed"] });
    renderAt(`/cases/${CASE_A}/questions`);
    expect(await screen.findByText(/We haven't read every letter yet. Read the letter again before you confirm./)).toBeInTheDocument();
    expect(button()).toBeDisabled();
    expect(screen.queryByText(/Everything is confirmed/)).not.toBeInTheDocument();
  });
});

test("a letter question the expert had typed offers to remove theirs", async () => {
  asked({ questions: [question({ same_as: MINE }), mine()], assumptions: [] });
  let deleted: string | null = null;
  server.use(
    http.delete("/v1/cases/:caseId/questions/:id", ({ params }) => {
      deleted = String(params.id);
      return new HttpResponse(null, { status: 204 });
    }),
  );
  const { user } = renderAt(`/cases/${CASE_A}/questions`);
  const card = await screen.findByRole("article", { name: "Question 1" });
  expect(within(card).getByText("This looks like question 2, which you added.")).toBeInTheDocument();
  await user.click(within(card).getByRole("button", { name: "Keep the letter's and delete mine" }));
  await waitFor(() => expect(deleted).toBe(MINE));
});

test("a question the expert added can be deleted, and a letter question cannot", async () => {
  asked({ questions: [question(), mine()], assumptions: [] });
  let deleted: { id: string; version: string | null } | null = null;
  server.use(
    http.delete("/v1/cases/:caseId/questions/:id", ({ params, request }) => {
      deleted = { id: String(params.id), version: request.headers.get("if-match") };
      return new HttpResponse(null, { status: 204 });
    }),
  );
  const { user } = renderAt(`/cases/${CASE_A}/questions`);
  const card = await screen.findByRole("article", { name: "Question 2" });
  expect(within(screen.getByRole("article", { name: "Question 1" })).queryByRole("button", { name: "Delete question" })).not.toBeInTheDocument();
  await user.click(within(card).getByRole("button", { name: "Delete question" }));
  expect(deleted).toBeNull();
  await user.click(within(card).getByRole("button", { name: "Yes, delete it" }));
  await waitFor(() => expect(deleted).toEqual({ id: MINE, version: '"1"' }));
});
