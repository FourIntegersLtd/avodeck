// S06, seen on the live site: one true message while a letter is being read, a question the expert had typed
// is not silently doubled, and a question the expert added can be deleted and corrected.
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test } from "vitest";
import { http, HttpResponse, json, server } from "../../test/api";
import { CASE_A } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { casePack, inCase, question, questions } from "./testing";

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
  const box = await screen.findByRole("dialog", { name: "Delete question 2?" });
  await user.click(within(box).getByRole("button", { name: "Yes, delete it" }));
  await waitFor(() => expect(deleted).toEqual({ id: MINE, version: '"1"' }));
});

test("the form is empty again after adding, so the next question is not typed inside the last", async () => {
  asked({ questions: [question()], assumptions: [] });
  server.use(http.post("/v1/cases/:caseId/questions", () => json(mine(), 201)));
  const { user } = renderAt(`/cases/${CASE_A}/questions`);
  await user.click(await screen.findByRole("button", { name: "Add a question we missed" }));
  await user.type(screen.getByLabelText("The question in the letter's words"), "Were the results acted on?");
  await user.type(screen.getByLabelText("Paragraph reference (e.g. 4(a))"), "4(b)");
  await user.click(screen.getByRole("button", { name: "Add question" }));
  await user.click(await screen.findByRole("button", { name: "Add a question we missed" }));
  expect(screen.getByLabelText("The question in the letter's words")).toHaveValue("");
  expect(screen.getByLabelText("Paragraph reference (e.g. 4(a))")).toHaveValue("");
});

test("an added question is the expert's: never 'The letter says', and its words and paragraph can be changed", async () => {
  asked({ questions: [mine({ confirmed_text: "Were the results acted on in time?", status: "edited", text_verbatim: "Garbled text", para_ref: "4(a)" })], assumptions: [] });
  let sent: unknown;
  server.use(
    http.patch("/v1/cases/:caseId/questions/:id", async ({ request }) => {
      sent = await request.json();
      return HttpResponse.json(mine({ version: 2 }), { headers: { etag: '"2"' } });
    }),
  );
  const { user } = renderAt(`/cases/${CASE_A}/questions`);
  const card = await screen.findByRole("article", { name: "Question 2" });
  expect(within(card).getByText("Were the results acted on in time?")).toBeInTheDocument();
  expect(within(card).getByText("You added this")).toBeInTheDocument();
  expect(within(card).queryByText("The letter says:")).not.toBeInTheDocument();
  expect(within(card).queryByText("Garbled text")).not.toBeInTheDocument();
  await user.click(within(card).getByRole("button", { name: "Edit wording" }));
  const para = within(card).getByLabelText("Paragraph reference (e.g. 4(a))");
  expect(para).toHaveValue("4(a)");
  await user.clear(para);
  await user.type(para, "4(c)");
  await user.click(within(card).getByRole("button", { name: "Save the wording" }));
  await waitFor(() => expect(sent).toEqual({ text: "Were the results acted on in time?", para_ref: "4(c)" }));
});

test("the pack's suggestion about expertise is a question with Yes and No, not a mark the expert made", async () => {
  asked({ questions: [question({ kind: "causation", outside_expertise: true, outside_expertise_source: "pack" })], assumptions: [] });
  const sent: unknown[] = [];
  server.use(
    http.patch("/v1/cases/:caseId/questions/:id", async ({ request }) => {
      sent.push(await request.json());
      // still unanswered as far as the screen is told, so the second answer can be given in the same test
      return HttpResponse.json(question({ kind: "causation", outside_expertise: true, outside_expertise_source: "pack" }), { headers: { etag: '"1"' } });
    }),
  );
  const { user } = renderAt(`/cases/${CASE_A}/questions`);
  const card = await screen.findByRole("article", { name: "Question 1" });
  expect(within(card).getByText(`Is this outside your expertise as a ${casePack("launch").profession}?`)).toBeInTheDocument();
  expect(within(card).queryByText("You marked this question as outside your expertise.")).not.toBeInTheDocument();
  await user.click(within(card).getByRole("button", { name: "Yes" }));
  await waitFor(() => expect(sent).toEqual([{ outside_expertise: true }]));
  await user.click(within(card).getByRole("button", { name: "No" }));
  await waitFor(() => expect(sent).toEqual([{ outside_expertise: true }, { outside_expertise: false }]));
});

test("a question in your own wording shows as confirmed like any other, with no Confirm button", async () => {
  asked({ questions: [question({ status: "edited", confirmed_text: "Were the results acted on?" })], assumptions: [] });
  renderAt(`/cases/${CASE_A}/questions`);
  const card = await screen.findByRole("article", { name: "Question 1" });
  expect(within(card).getByText("Confirmed")).toBeInTheDocument();
  expect(within(card).queryByRole("button", { name: "Confirm" })).not.toBeInTheDocument();
});

test.each([
  ["edited", "Your wording is saved, and this is now confirmed."],
  ["suggested", "Your wording is saved. Confirm it when you're ready."],
] as const)("saving the wording says what it did (%s)", async (status, said) => {
  asked({ questions: [question()], assumptions: [] });
  server.use(http.patch("/v1/cases/:caseId/questions/:id", () => HttpResponse.json(question({ status, version: 2 }), { headers: { etag: '"2"' } })));
  const { user } = renderAt(`/cases/${CASE_A}/questions`);
  const card = await screen.findByRole("article", { name: "Question 1" });
  await user.click(within(card).getByRole("button", { name: "Edit wording" }));
  await user.click(within(card).getByRole("button", { name: "Save the wording" }));
  expect(await within(card).findByText(said)).toBeInTheDocument();
});

test("a question with the expert's writing on it says why it can't be deleted", async () => {
  asked({ questions: [mine()], assumptions: [] });
  server.use(http.delete("/v1/cases/:caseId/questions/:id", () => HttpResponse.json({ error: { code: "question_has_writing", message: "x" } }, { status: 409 })));
  const { user } = renderAt(`/cases/${CASE_A}/questions`);
  const card = await screen.findByRole("article", { name: "Question 2" });
  await user.click(within(card).getByRole("button", { name: "Delete question" }));
  await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Yes, delete it" }));
  expect(await screen.findByText("You've already written on this question, so it can't be deleted.")).toBeInTheDocument();
});

test("a letter question confirmed in its own words offers no rewording; the expert's own still does", async () => {
  asked({ questions: [question({ status: "confirmed" }), mine({ status: "confirmed" })], assumptions: [] });
  renderAt(`/cases/${CASE_A}/questions`);
  const letter = await screen.findByRole("article", { name: "Question 1" });
  expect(within(letter).queryByRole("button", { name: "Edit wording" })).not.toBeInTheDocument();
  // its kind can still be changed
  await userEvent.setup().click(within(letter).getByRole("button", { name: "Change kind of question" }));
  expect(within(letter).getByRole("combobox")).toBeInTheDocument();
  expect(within(letter).queryByRole("button", { name: "Save the wording" })).not.toBeInTheDocument();
  await userEvent.setup().click(within(letter).getByRole("button", { name: "Done" }));
  expect(within(letter).queryByRole("combobox")).not.toBeInTheDocument();
  expect(within(screen.getByRole("article", { name: "Question 2" })).getByRole("button", { name: "Edit wording" })).toBeInTheDocument();
});
