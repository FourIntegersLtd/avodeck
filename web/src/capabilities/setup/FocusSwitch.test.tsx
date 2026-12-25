// S06 What you've been asked, the expert's switch for focused review (decision 0039, amended): "Focus on the issues in
// this case". It shows only while the staff flag is on for the case (the server says so), can be reached again later,
// and decides whether the setup goes on to the Issues step. The server resolves the answer; the browser only shows it
// and sends the expert's choice.
import { screen, waitFor } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { http, HttpResponse, json, server } from "../../test/api";
import { CASE_A } from "../../test/fixtures";
import { axeViolations, renderAt } from "../../test/render";
import { focus, focusChoice, inCase, nowFocusChoice, nowFocus, question, questions } from "./testing";

const LABEL = "Focus on the issues in this case";
const HELP = "Sort the records into piles by the issues you confirm.";

function asked(over: Parameters<typeof questions>[0] = {}) {
  inCase("launch");
  const body = questions({ questions: [question({ status: "confirmed" })], ...over });
  server.use(http.get("/v1/cases/:caseId/questions", () => json(body)));
}

describe("the switch on What you've been asked", () => {
  test("is not there while the staff flag is off", async () => {
    asked();
    renderAt(`/cases/${CASE_A}/questions`);
    await screen.findByRole("heading", { level: 1, name: "What you've been asked" });
    expect(screen.queryByRole("switch")).not.toBeInTheDocument();
  });

  test("shows what the server resolved, in plain words, and passes axe", async () => {
    asked();
    nowFocusChoice({ available: true, case_choice: null, account_default: true, on: true });
    const { container } = renderAt(`/cases/${CASE_A}/questions`);
    const toggle = await screen.findByRole("switch", { name: LABEL });
    expect(toggle).toHaveAttribute("aria-checked", "true");
    expect(screen.getByText(new RegExp(HELP))).toBeInTheDocument();
    expect(screen.queryByText(/^This is on\. Next/)).toBeNull(); // nobody pressed it just now
    expect(await axeViolations(container)).toEqual([]);
  });

  test("records the choice, shows the new answer and can be changed again", async () => {
    asked();
    let on = false;
    const sent: unknown[] = [];
    server.use(
      http.get("/v1/cases/:caseId/focus-choice", () => json(focusChoice({ available: true, case_choice: on, on }))),
      http.put("/v1/cases/:caseId/focus-choice", async ({ request }) => {
        const body = (await request.json()) as { enabled: boolean };
        sent.push(body);
        on = body.enabled;
        return HttpResponse.json(focusChoice({ available: true, case_choice: on, on }));
      }),
    );
    const { user } = renderAt(`/cases/${CASE_A}/questions`);
    const toggle = await screen.findByRole("switch", { name: LABEL });
    expect(toggle).toHaveAttribute("aria-checked", "false");
    await user.click(toggle);
    await waitFor(() => expect(screen.getByRole("switch", { name: LABEL })).toHaveAttribute("aria-checked", "true"));
    // ROUGH-017: it says what happens next, once, for the person who has just switched it on
    expect(screen.getByText("This is on. Next, check the issues, the words we look for and the dates you will read in full. Your records are sorted by what you confirm there.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Go to the issues" })).toHaveAttribute("href", `/cases/${CASE_A}/issues`);
    await user.click(screen.getByRole("switch", { name: LABEL }));
    await waitFor(() => expect(screen.getByRole("switch", { name: LABEL })).toHaveAttribute("aria-checked", "false"));
    expect(sent).toEqual([{ enabled: true }, { enabled: false }]);
    expect(screen.queryByRole("link", { name: "Go to the issues" })).toBeNull();
  });

  test("is still there once the questions are confirmed, so the choice can be changed later", async () => {
    asked({ locked: true });
    nowFocusChoice({ available: true, case_choice: false, on: false });
    renderAt(`/cases/${CASE_A}/questions`);
    expect(await screen.findByRole("switch", { name: LABEL })).toHaveAttribute("aria-checked", "false");
  });

  test("says so when the choice could not be saved, and keeps what was shown", async () => {
    asked();
    nowFocusChoice({ available: true, case_choice: false, on: false });
    server.use(http.put("/v1/cases/:caseId/focus-choice", () => HttpResponse.json({ error: { code: "server_error", message: "x" } }, { status: 500 })));
    const { user } = renderAt(`/cases/${CASE_A}/questions`);
    await user.click(await screen.findByRole("switch", { name: LABEL }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.getByRole("switch", { name: LABEL })).toHaveAttribute("aria-checked", "false");
  });

  test("the next step is the Issues step only while it is on for the case", async () => {
    asked({ locked: true });
    nowFocusChoice({ available: true, case_choice: true, on: true });
    renderAt(`/cases/${CASE_A}/questions`);
    expect(await screen.findByRole("link", { name: /Continue/ })).toHaveAttribute("href", `/cases/${CASE_A}/issues`);
  });

  test("the next step skips the Issues step when the choice is off", async () => {
    asked({ locked: true });
    nowFocusChoice({ available: true, case_choice: false, on: false });
    renderAt(`/cases/${CASE_A}/questions`);
    expect(await screen.findByRole("link", { name: /Continue/ })).toHaveAttribute("href", `/cases/${CASE_A}/preparing`);
  });
});

describe("the Issues step with the choice off", () => {
  test("does not ask for the issues and points back to the switch", async () => {
    inCase("launch");
    nowFocusChoice({ available: true, case_choice: false, on: false });
    let asked404 = 0;
    server.use(http.get("/v1/cases/:caseId/focus", () => ((asked404 += 1), HttpResponse.json({ error: { code: "not_found", message: "x" } }, { status: 404 }))));
    renderAt(`/cases/${CASE_A}/issues`);
    expect(await screen.findByText(/is off\. Switch it on in/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to what you've been asked" })).toHaveAttribute("href", `/cases/${CASE_A}/questions`);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(asked404).toBe(0);
  });

  test("shows the issues again once the choice is on", async () => {
    inCase("launch");
    nowFocusChoice({ available: true, case_choice: true, on: true });
    nowFocus({});
    renderAt(`/cases/${CASE_A}/issues`);
    expect(await screen.findByRole("heading", { level: 1, name: "Issues and the dates you will read in full" })).toBeInTheDocument();
    expect(focus().issues.length).toBeGreaterThan(0);
  });
});
