// Rough edges a browser pass found on slice C's screens (A-02, A-03, A-07, A-08, U-073, U-074).
import { typeBorn } from "./Born.testing";
import { screen, waitFor, within } from "@testing-library/react";
import { expect, test, vi } from "vitest";
import { apiError, http, HttpResponse, json, server, signedIn } from "../../test/api";
import { CASE_A, CASE_B, me } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { hold } from "./busyTesting";
import { caseItem, casePack, combination, inCase, jurisdiction, question, questions } from "./testing";

function conflicts(over: Record<string, unknown> = {}) {
  inCase("launch");
  server.use(
    http.get("/v1/cases/:caseId/conflicts", () =>
      json({
        questions: [
          { key: "knows_people", text: "Do you know any of the people in this case?", detail_required: true, answer: "no", detail: null },
          { key: "holds_a_stake", text: "Do you hold a stake in the result?", detail_required: false, answer: null, detail: null },
        ],
        complete: false,
        paragraph: null,
        other_cases: { checked: 0, matches: 0, organisations: [] },
        coverage_question: "Were you working throughout the period of the case?",
        coverage: { status: "unknown", period_start: null, period_end: null },
        warnings: [],
        declared_at: null,
        outcome: null,
        ...over,
      }),
    ),
  );
  return renderAt(`/cases/${CASE_A}/conflicts`);
}

test("an answer we do not know yet is written out, not drawn as a choice to press", async () => {
  conflicts();
  const row = await screen.findByRole("group", { name: "Were you working throughout the period of the case?" });
  expect(within(row).getByText("Not known yet")).not.toHaveClass("av-pill");
});

test("the conflicts screen says how many are answered and sets the profile's answer apart", async () => {
  const { user } = conflicts();
  expect(await screen.findByText("1 of 2 answered")).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "Checked from your profile" })).toBeInTheDocument();
  const second = screen.getByRole("radiogroup", { name: "Do you hold a stake in the result?" });
  await user.click(within(second).getByRole("radio", { name: "No" }));
  expect(screen.getByText("2 of 2 answered")).toBeInTheDocument();
});

test("a confirmed question answered for its timing only says so", async () => {
  inCase("launch");
  server.use(
    http.get("/v1/cases/:caseId/questions", () =>
      json(questions({ questions: [question({ kind: "causation", status: "confirmed", outside_expertise: true, outside_expertise_source: "pack", answer_parts: ["timing"] })] })),
    ),
  );
  renderAt(`/cases/${CASE_A}/questions`);
  const card = await screen.findByRole("article", { name: "Question 1" });
  expect(within(card).getByText("Your report will answer the timing part only.")).toBeInTheDocument();
});

test("adding a further letter lands on the letter, not at the top of the case details", async () => {
  const scrolled: string[] = [];
  Element.prototype.scrollIntoView = vi.fn(function (this: Element) {
    scrolled.push(this.id);
  });
  inCase("launch");
  server.use(
    http.get("/v1/cases/:caseId/questions", () => json(questions({ questions: [question({ status: "suggested" })] }))),
    http.get("/v1/cases/:caseId", () => HttpResponse.json(caseItem("launch"), { headers: { etag: '"1"' } })),
    http.get("/v1/jurisdictions/:code", () => json(jurisdiction("launch"))),
    http.get("/v1/cases/:caseId/instructions", () => json([])),
  );
  const { user } = renderAt(`/cases/${CASE_A}/questions`);
  await user.click(await screen.findByRole("link", { name: "Got a further letter or phone call? Add it" }));
  await waitFor(() => expect(scrolled).toContain("setup-letter"));
});

function newCase() {
  signedIn({ me: me(), pack: casePack("launch") });
  const second = hold();
  server.use(
    http.get("/v1/packs", () => json([combination("launch")])),
    http.get("/v1/jurisdictions/:code", () => json(jurisdiction("launch"))),
    http.post("/v1/cases", () => HttpResponse.json(caseItem("launch", { id: CASE_B }), { status: 201, headers: { etag: '"1"' } })),
    http.post("/v1/cases/:caseId/uploads", () => json({ upload_id: "a6666666-6666-4666-8666-666666666666", chunk_size: 5, chunk_count: 2 }, 201)),
    http.put("/v1/uploads/:id/chunks/:n", async ({ params }) => {
      if (params.n === "2") await second.enter();
      return new HttpResponse(null, { status: 204 });
    }),
    http.post("/v1/uploads/:id/complete", () => json({ document_id: "b7777777-7777-4777-8777-777777777777" })),
    http.get("/v1/cases/:caseId/files", () => json([])),
  );
  return { ...renderAt("/cases/new"), second };
}

test("the case's short name stops at the length the server takes", async () => {
  newCase();
  expect(await screen.findByLabelText("A short name for the case")).toHaveAttribute("maxlength", "200");
});

test("a file being sent says how much of it has gone", async () => {
  const { user, second } = newCase();
  await screen.findByLabelText("A short name for the case");
  const box = screen.getByText("Medical records").closest(".av-dropzone") as HTMLElement;
  await user.upload(box.querySelector("input[type=file]") as HTMLInputElement, new File([new Uint8Array(10)], "records.pdf", { type: "application/pdf" }));
  expect(await screen.findByText("50% sent")).toBeInTheDocument();
  second.release();
  await waitFor(() => expect(screen.queryByText("50% sent")).toBeNull());
});

function details(sent: string[]) {
  inCase("launch");
  server.use(
    http.get("/v1/cases/:caseId", () => HttpResponse.json(caseItem("launch"), { headers: { etag: '"1"' } })),
    http.get("/v1/jurisdictions/:code", () => json(jurisdiction("launch"))),
    http.get("/v1/cases/:caseId/instructions", () => json([])),
    http.get("/v1/cases/:caseId/instructing-parties", () => json({ current: [], history: [], joint: false })),
    http.get("/v1/cases/:caseId/subject", () => json({ identity_recorded: false, date_of_birth_recorded: false })),
    http.put("/v1/cases/:caseId/subject/identity", () => {
      sent.push("identity");
      return apiError(422, "invalid", { fields: ["body.date_of_birth"] });
    }),
  );
  return renderAt(`/cases/${CASE_A}/details`);
}

const box = (name: string) => document.querySelector<HTMLInputElement>(`input[name="${name}"]`)!;

test("pressing Enter in a case details box does not save the whole page", async () => {
  const sent: string[] = [];
  const { user } = details(sent);
  await screen.findByRole("button", { name: "Save case details" });
  await waitFor(() => expect(box("subject_name")).not.toBeNull());
  await user.type(box("subject_name"), "Zelda Quuxmore{Enter}");
  expect(sent).toEqual([]);
  await user.click(screen.getByRole("button", { name: "Save case details" }));
  await waitFor(() => expect(sent).toEqual(["identity"]));
});

test("a refused date of birth shows how to write it", async () => {
  const { user } = details([]);
  await screen.findByRole("button", { name: "Save case details" });
  await waitFor(() => expect(box("subject_name")).not.toBeNull());
  await user.type(box("subject_name"), "Zelda Quuxmore");
  await typeBorn(user, "31", "02", "1961");
  await user.click(screen.getByRole("button", { name: "Save case details" }));
  await waitFor(() => expect(box("subject_born_day")).toHaveAccessibleDescription(/Write the date like this: \d\d\/\d\d\/1961/));
});

test("a two-figure year is refused before anything is saved (R4-10)", async () => {
  const sent: string[] = [];
  const { user } = details(sent);
  await screen.findByRole("button", { name: "Save case details" });
  await waitFor(() => expect(box("subject_name")).not.toBeNull());
  await user.type(box("subject_name"), "Zelda Quuxmore");
  await typeBorn(user, "04", "03", "61");
  await user.click(screen.getByRole("button", { name: "Save case details" }));
  await waitFor(() => expect(box("subject_born_day")).toHaveAccessibleDescription(/Write the date like this: \d\d\/\d\d\/1961/));
  expect(sent).toEqual([]);
});
