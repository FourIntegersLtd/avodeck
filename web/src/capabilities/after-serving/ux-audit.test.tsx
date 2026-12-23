// The 22 Dec 2026 UX audit on the Court step: U-008, U-056, U-058, U-076 and copy.
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { screen, waitFor, within } from "@testing-library/react";
import { expect, test } from "vitest";
import { hasMessage, t } from "../../foundation/i18n";
import { apiError, http, server } from "../../test/api";
import { CASE_A } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { AFTER_MESSAGES as M } from "./words";
import { change, DOC, served, serve } from "./testing";

const at = (segment: string) => `/cases/${CASE_A}/${segment}`;
const unserved = () => served({ version: null, paragraphs: [] });

test("U-008 U-076: before the report is served the Court step doesn't say it was, and says what will be here", async () => {
  serve("launch", { served: unserved() });
  renderAt(at("served"));
  expect(await screen.findByRole("heading", { level: 2, name: "After you serve your report" })).toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: M["after_serving.served.title"]! })).toBeNull();
  expect(screen.getByText("Your report hasn't been served yet. Once it is, this is where you'll handle court orders, questions from the other side and the trial.")).toBeInTheDocument();
});

test("U-056: before the report is served the supplementary report screen says why, with nothing to draft", async () => {
  serve("launch", { served: unserved() });
  renderAt(at("correct-report"));
  expect(await screen.findByText("Your report hasn't been served yet. A supplementary report is only for a report you have served.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: M["after_serving.change.build"]! })).toBeNull();
});

test("U-056: a not_served refusal is said in words", async () => {
  serve("launch", { changes: [change()] });
  server.use(http.post("/v1/cases/:caseId/report-changes/supplementary", () => apiError(409, "not_served")));
  const { user } = renderAt(at("correct-report"));
  await user.click(await screen.findByRole("button", { name: M["after_serving.change.build"]! }));
  expect(await screen.findByRole("alert")).toHaveTextContent("A supplementary report is only for a report you have served.");
});

test("U-056: cancelling the question leaves the case off hold", async () => {
  const { sent, record } = serve("launch");
  server.use(http.post("/v1/cases/:caseId/hold", async ({ request }) => (await record(request), apiError(500, "server_error"))));
  const { user } = renderAt(at("court-orders"));
  await user.click(await screen.findByRole("button", { name: M["after_serving.hold.put"]! }));
  const ask = await screen.findByRole("dialog", { name: M["after_serving.hold.put"]! });
  await user.click(within(ask).getByRole("button", { name: /cancel/i }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(sent).toHaveLength(0);
});

test.each([
  ["court-orders", "after_serving.orders.add", "after_serving.orders.made_on"],
  ["court-orders", "after_serving.hearings.add", "after_serving.hearings.type"],
  ["written-questions", "after_serving.questions.add", "after_serving.questions.received_on"],
])("U-056: on %s, %s opens a form with the cursor in it, and Escape closes it", async (segment, opener, first) => {
  serve("launch");
  const { user } = renderAt(at(segment));
  await user.click(await screen.findByRole("button", { name: M[opener]! }));
  await waitFor(() => expect(screen.getByLabelText(M[first]!)).toHaveFocus());
  await user.keyboard("{Escape}");
  expect(screen.queryByLabelText(M[first]!)).toBeNull();
});

test("U-056: another paragraph's form takes the cursor and Escape closes it", async () => {
  serve("launch", { changes: [change()] });
  const { user } = renderAt(at("correct-report"));
  await user.click(await screen.findByRole("button", { name: M["after_serving.change.another"]! }));
  await waitFor(() => expect(screen.getByRole("radio", { name: M["after_serving.change.kind.correction"]! })).toHaveFocus());
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("radiogroup")).toBeNull();
});

test("U-076: with no file yet, there is a way to add one and to pick one already added", async () => {
  serve("launch");
  const { user } = renderAt(at("written-questions"));
  await user.click(await screen.findByRole("button", { name: M["after_serving.questions.add"]! }));
  expect(screen.getByRole("link", { name: "Add the file" })).toHaveAttribute("href", at("papers/add"));
  await screen.findByRole("option", { name: "their-questions.pdf" });
  await user.selectOptions(screen.getByLabelText("Which file is it?"), DOC);
  await waitFor(() => expect(screen.queryByText(M["after_serving.questions.document_needed"]!)).toBeNull());
});

test("U-076: the other expert's report offers the same two ways", async () => {
  serve("launch");
  const { user } = renderAt(at("new-material"));
  expect(await screen.findByRole("link", { name: "Add the file" })).toHaveAttribute("href", at("papers/add"));
  await screen.findByRole("option", { name: "their-questions.pdf" });
  await user.selectOptions(screen.getByLabelText("Which file is it?"), DOC);
  expect(await screen.findByRole("button", { name: M["after_serving.new.register"]! })).toBeInTheDocument();
});

test("U-076: labels are in sentence case and body size", () => {
  const css = readFileSync(resolve(__dirname, "after-serving.css"), "utf8");
  expect(css).not.toContain("text-transform: uppercase");
  expect(css).toMatch(/\.av-after-label[^{]*\{[^}]*font-size: 17px/);
});

test.each(["written_questions", "written_question_answers", "expert_meeting_signed", "expert_meeting_sent", "trial", "hearing"])(
  "U-058: the reminder for %s says what is due, never that something changed",
  (kind) => {
    const key = `notifications.kind.deadline.${kind}`;
    expect(hasMessage(key)).toBe(true);
    expect(t(key, { case: "Mrs A" })).toMatch(/^Due soon for Mrs A: [a-z]/);
  },
);

test("copy: the court orders intro is plain", async () => {
  serve("launch");
  renderAt(at("court-orders"));
  expect(await screen.findByText("If the court sets a date, we use it. Add each court order and we'll move your deadlines, keeping a record of every change.")).toBeInTheDocument();
});

test.each([
  ["written-questions", "after_serving.questions.not_served"],
  ["new-material", "after_serving.new.not_served"],
])("N-046: %s on an unserved case says what is needed and offers no action", async (segment, key) => {
  serve("launch", { served: served({ version: null, paragraphs: [] }), pages: [] });
  renderAt(at(segment));
  expect(await screen.findByText(AFTER_MESSAGES[key]!)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: AFTER_MESSAGES["after_serving.questions.add_submit"] })).not.toBeInTheDocument();
  expect(screen.queryByText(AFTER_MESSAGES["after_serving.files.add"]!)).not.toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: AFTER_MESSAGES["after_serving.new.title"] })).not.toBeInTheDocument();
});
