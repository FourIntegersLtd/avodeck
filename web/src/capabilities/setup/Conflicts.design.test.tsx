// S05 as drawn on the design board: the role-coverage question "from your profile", the bundle-preparing
// footer linked to the Preparing screen, and one "Confirm and continue" that saves, declares and moves on.
import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { apiError, http, json, server } from "../../test/api";
import { CASE_A } from "../../test/fixtures";
import { axeViolations, renderAt } from "../../test/render";
import { casePack, inCase, launchWords, note, type PackRun } from "./testing";

/** The pack's own word for who the case is about: never written in a test (rule 11). */
const subject = (run: PackRun) => String(casePack(run).vocabulary.subject);

const questionsList = [
  { key: "knows_people", text: "Do you know any of the people in this case?", detail_required: true, answer: "no", detail: null },
  { key: "holds_a_stake", text: "Do you hold a stake in the result?", detail_required: false, answer: "no", detail: null },
];

function state(over: Record<string, unknown> = {}) {
  return {
    questions: questionsList,
    complete: true,
    paragraph: "I confirm I have no conflict.",
    other_cases: { checked: 3, matches: 0, organisations: ["Northgate", "Your practice"] },
    coverage_question: "Were you working throughout the period of the case?",
    coverage: { status: "covered", period_start: "2024-02-01", period_end: "2024-08-31" },
    warnings: [],
    declared_at: null,
    outcome: null,
    ...over,
  };
}

function open(run: PackRun, over: Record<string, unknown> = {}) {
  inCase(run);
  server.use(http.get("/v1/cases/:caseId/conflicts", () => json(state(over))));
}

describe.each<PackRun>(["launch", "fixture"])("under the %s packs", (run) => {
  test("the role-coverage question shows the pack's words and where the answer comes from", async () => {
    open(run);
    const { container } = renderAt(`/cases/${CASE_A}/conflicts`);
    const row = await screen.findByRole("group", { name: "Were you working throughout the period of the case?" });
    expect(within(row).getByText("From your profile")).toBeInTheDocument();
    expect(within(row).getByText("Yes")).toBeInTheDocument();
    if (run === "fixture") expect(document.body.textContent).not.toMatch(launchWords());
    expect(await axeViolations(container)).toEqual([]);
  });
});

test("a part-covered period says so beside the coverage question", async () => {
  open("launch", { coverage: { status: "partial", period_start: null, period_end: null } });
  renderAt(`/cases/${CASE_A}/conflicts`);
  const row = await screen.findByRole("group", { name: "Were you working throughout the period of the case?" });
  expect(within(row).getByText("Part of it")).toBeInTheDocument();
});

test("while the bundle is being prepared the footer says how long is left and links to it", async () => {
  open("launch");
  server.use(http.get("/v1/cases/:caseId/process", () => json({ job: { id: "e1111111-1111-4111-8111-111111111111", kind: "process_bundle", status: "running", step: "ocr", pct: 40, eta_seconds: 240, error_code: null } })));
  renderAt(`/cases/${CASE_A}/conflicts`);
  expect(await screen.findByText("While we prepare your bundle")).toBeInTheDocument();
  const link = await screen.findByRole("link", { name: "Your bundle is still being prepared: about 4 minutes left" });
  expect(link).toHaveAttribute("href", `/cases/${CASE_A}/preparing`);
});

test("with no job running the footer says nothing about preparing", async () => {
  open("launch");
  renderAt(`/cases/${CASE_A}/conflicts`);
  await screen.findByRole("button", { name: "Confirm and continue" });
  expect(screen.queryByText(/still being prepared/)).toBeNull();
  expect(screen.queryByRole("button", { name: "Save my answers" })).toBeNull();
});

test("Confirm and continue saves the answers, declares them and opens the questions", async () => {
  open("launch", { complete: false, paragraph: null, questions: questionsList.map((q) => ({ ...q, answer: null })) });
  const calls: string[] = [];
  server.use(
    http.put("/v1/cases/:caseId/conflicts", () => {
      calls.push("put");
      return json(state());
    }),
    http.post("/v1/cases/:caseId/conflicts/declare", () => {
      calls.push("declare");
      return json({ declared_at: "2026-10-17T09:00:00Z", outcome: "none", note: note("conflict_declared") });
    }),
    http.get("/v1/cases/:caseId/questions", () => json({ questions: [], assumptions: [], locked: false, reading: true, reopened: false, rejected: 0, warnings: [], version_no: 1, instruction_version_id: null })),
  );
  const { user, router } = renderAt(`/cases/${CASE_A}/conflicts`);
  for (const name of ["Do you know any of the people in this case?", "Do you hold a stake in the result?"]) {
    await user.click(within(await screen.findByRole("radiogroup", { name })).getByRole("radio", { name: "No" }));
  }
  await user.click(screen.getByRole("button", { name: "Confirm and continue" }));
  await waitFor(() => expect(router.state.location.pathname).toBe(`/cases/${CASE_A}/questions`));
  expect(calls).toEqual(["put", "declare"]);
});

test("the title is a level-1 heading and the intro counts the questions you can answer, not the one read from the profile", async () => {
  open("launch");
  renderAt(`/cases/${CASE_A}/conflicts`);
  expect(await screen.findByRole("heading", { level: 1, name: "A quick check before you start" })).toBeInTheDocument();
  expect(screen.getByText(/2 questions\. Anything you declare here goes into your report's conflicts section automatically\./)).toBeInTheDocument();
});

test("the role-coverage answer is drawn as Yes and No with the answer marked", async () => {
  open("launch");
  renderAt(`/cases/${CASE_A}/conflicts`);
  const row = await screen.findByRole("group", { name: "Were you working throughout the period of the case?" });
  expect(within(row).getByText("Yes")).toHaveClass("av-pill--selected");
  expect(within(row).getByText("No")).not.toHaveClass("av-pill--selected");
});

test("stepping back is a red outline button and the balance is not on this screen", async () => {
  open("launch");
  renderAt(`/cases/${CASE_A}/conflicts`);
  const back = await screen.findByRole("button", { name: "Step back from this case" });
  expect(back).toHaveClass("av-button--outline", "av-setup-stepback");
  expect(screen.queryByRole("region", { name: "Who you acted for in the last 12 months" })).toBeNull();
  expect(screen.getByRole("button", { name: "Confirm and continue" }).querySelector("svg")).not.toBeNull();
});

test("a bundle still being prepared shows how far it has got", async () => {
  open("launch");
  server.use(http.get("/v1/cases/:caseId/process", () => json({ job: { id: "e1111111-1111-4111-8111-111111111111", kind: "process_bundle", status: "running", step: "ocr", pct: 40, eta_seconds: 240, error_code: null } })));
  renderAt(`/cases/${CASE_A}/conflicts`);
  expect(await screen.findByRole("progressbar", { name: "Your bundle is still being prepared: about 4 minutes left" })).toHaveAttribute("value", "40");
});

test("the conflict check says how many other cases were compared and that none matched", async () => {
  open("launch");
  renderAt(`/cases/${CASE_A}/conflicts`);
  expect(await screen.findByText(`We've also checked 3 of your other cases, in Northgate and Your practice, for the same ${subject("launch")}: no matches.`)).toBeInTheDocument();
});

// Rule 11, decided 23 Dec: the word for who the case is about comes from the pack.
test("the other-cases line uses the fixture pack's word for who the case is about", async () => {
  open("fixture");
  renderAt(`/cases/${CASE_A}/conflicts`);
  expect(await screen.findByText(new RegExp(`for the same ${subject("fixture")}: no matches\\.`))).toBeInTheDocument();
});

test("a match asks the expert to look, and nothing is said when no case could be compared", async () => {
  open("launch", { other_cases: { checked: 2, matches: 1, organisations: ["Northgate"] } });
  const { unmount } = renderAt(`/cases/${CASE_A}/conflicts`);
  expect(await screen.findByText(`1 of your other cases is about the same ${subject("launch")}. Please look at it before you go on.`)).toBeInTheDocument();
  unmount();
  open("launch", { other_cases: { checked: 0, matches: 0, organisations: [] } });
  renderAt(`/cases/${CASE_A}/conflicts`);
  await screen.findByText("Confirm and continue");
  expect(screen.queryByText(/other cases/)).toBeNull();
});

// R6-05: the warning never depends on the pack; without the pack's word it names no party.
const WITHOUT_WORD = {
  "still loading": () => new Promise<never>(() => {}),
  "failed to load": () => apiError(500, "server_error"),
  "with no word for them": () => json({ ...casePack("launch"), vocabulary: {} }),
};

/** The case frame asks for the pack first and needs it; only the screen's own request goes without. */
function screenPack(answer: () => Response | Promise<never>) {
  let asked = 0;
  server.use(http.get("/v1/cases/:caseId/pack", () => (asked++ === 0 ? json(casePack("launch")) : answer())));
}

test.each(Object.entries(WITHOUT_WORD))("a match is still shown when the pack is %s", async (_state, answer) => {
  open("launch", { other_cases: { checked: 2, matches: 1, organisations: ["Northgate"] } });
  screenPack(answer);
  renderAt(`/cases/${CASE_A}/conflicts`);
  expect(await screen.findByText("1 of your other cases is about the same person. Please look at it before you go on.")).toBeInTheDocument();
});

test.each(Object.entries(WITHOUT_WORD))("no match is still reported when the pack is %s", async (_state, answer) => {
  open("launch");
  screenPack(answer);
  renderAt(`/cases/${CASE_A}/conflicts`);
  expect(await screen.findByText("We've also checked 3 of your other cases, in Northgate and Your practice, for the same person: no matches.")).toBeInTheDocument();
});
