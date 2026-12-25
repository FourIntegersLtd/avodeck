// S17 Final check: what failed with a "Fix it" way in, what passed, the tone warnings as places (never edits),
// running the check, and the colleague spot-check (link once, the code by email).
import { act, screen, waitFor, within } from "@testing-library/react";
import { delay } from "msw";
import { describe, expect, test } from "vitest";
import { humanise, t } from "../../foundation/i18n";
import { apiError, http, json, server } from "../../test/api";
import { CASE_A } from "../../test/fixtures";
import { FakeEventSource, liveJob } from "../../test/eventSource";
import { axeViolations, renderAt } from "../../test/render";
import { launchWords } from "../setup/testing";
import { casePack, checklistItems, checkResult, failedCheck, finalCheck, PARA, reportOut, sectionLabel, serve, settingsOut, spotOut, type PackRun } from "./testing";
import { REPORT_MESSAGES as M } from "./words";

const url = `/cases/${CASE_A}/final-check`;

describe.each<PackRun>(["launch", "fixture"])("under the %s packs", (run) => {
  test("shows what failed first, with a way to fix it, and passes axe", async () => {
    serve(run, { check: failedCheck() });
    const { container } = renderAt(url);
    expect(await screen.findByRole("heading", { level: 1, name: "Final check: 1 to fix, 1 passed, 1 not checked yet" })).toBeInTheDocument();
    const failed = screen.getByRole("listitem", { name: "Question 4 hasn't been answered yet." });
    expect(within(failed).getByRole("link", { name: M["report.check.fix"]! })).toHaveAttribute("href", `/cases/${CASE_A}/opinion?q=q4`);
    expect(screen.getByText(M["report.check.not_run"]!)).toBeInTheDocument();
    if (run === "fixture") expect(document.body.textContent).not.toMatch(launchWords());
    expect(await axeViolations(container)).toEqual([]);
  });
});

test("a clean run says what passed and offers signing on the same screen", async () => {
  serve("launch", { check: finalCheck() });
  renderAt(url);
  expect(await screen.findByRole("heading", { level: 1, name: M["report.sign.title_ready"]! })).toBeInTheDocument();
  expect(screen.queryByRole("img", { name: /checks passed/ })).toBeNull();
  expect(screen.getByText("2 passed")).toBeInTheDocument();
  expect(await screen.findByRole("button", { name: /^Sign and send to the / })).toBeInTheDocument();
});

test("a tone check that did not run is said so, never shown as nothing to warn about", async () => {
  serve("launch", { check: finalCheck({ warnings: [], warnings_status: "not_run" }) });
  renderAt(url);
  expect(await screen.findByText(M["report.check.warnings_not_run"]!)).toBeInTheDocument();
});

test("a tone check that ran and found nothing shows no note", async () => {
  serve("launch", { check: finalCheck({ warnings: [], warnings_status: "done" }) });
  renderAt(url);
  expect(await screen.findByRole("heading", { level: 1, name: M["report.sign.title_ready"]! })).toBeInTheDocument();
  expect(screen.queryByText(M["report.check.warnings_not_run"]!)).not.toBeInTheDocument();
});

test("while something fails, signing is not offered", async () => {
  serve("launch", { check: failedCheck() });
  renderAt(url);
  expect(await screen.findByText("Fix 1 thing first")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^Sign and send to the / })).toBeNull();
});

test("a check name falls back to the key in plain words when the API sends none", async () => {
  serve("launch", { check: finalCheck({ passed: false, results: [checkResult({ key: "some_new_check", outcome: "failed", text: null, count: 2 })] }) });
  renderAt(url);
  expect(await screen.findByText(humanise("some_new_check"))).toBeInTheDocument();
});

test("before the first run it says so and runs the check, then shows the result", async () => {
  serve("launch", { check: null });
  let ran = false;
  server.use(
    http.post("/v1/cases/:caseId/report/final-check", () => ((ran = true), json({ job_id: "j" }, 202))),
    http.get("/v1/cases/:caseId/report/final-check/latest", () => (ran ? json(finalCheck()) : apiError(404, "not_found"))),
  );
  const { user } = renderAt(url);
  expect(await screen.findByText(M["report.check.none"]!)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: M["report.check.run"]! }));
  expect(await screen.findByText(M["report.check.running"]!)).toBeInTheDocument();
  await waitFor(() => expect(FakeEventSource.open()).toHaveLength(1));
  act(() => FakeEventSource.open()[0]!.emitJobs([liveJob({ id: "j", kind: "final_check", status: "running" })]));
  act(() => FakeEventSource.open()[0]!.emitJobs([liveJob({ id: "j", kind: "final_check", status: "done" })])); // a later change, not the first snapshot
  expect(await screen.findByRole("heading", { level: 1, name: M["report.sign.title_ready"]! })).toBeInTheDocument();
});

test("Check my report asks the server to build first, then check", async () => {
  serve("launch", { check: null });
  let asked: string | null = null;
  server.use(http.post("/v1/cases/:caseId/report/final-check", ({ request }) => ((asked = new URL(request.url).search), json({ job_id: "j" }, 202))));
  const { user } = renderAt(url);
  await user.click(await screen.findByRole("button", { name: "Check my report" }));
  await waitFor(() => expect(asked).toBe("?build=true"));
});

test("the passed checks are folded behind See what passed, each named in a sentence", async () => {
  serve("launch", { check: finalCheck({ results: [checkResult({ key: "citations_resolve", text: null }), checkResult({ key: "report_built", text: null })] }) });
  const { user } = renderAt(url);
  const open = await screen.findByRole("button", { name: "See what passed" });
  expect(screen.queryByText("Your report is built")).toBeNull();
  await user.click(open);
  expect(screen.getByText("Your report is built")).toBeInTheDocument();
  expect(screen.getByText("Every fact you cite points to a page you checked")).toBeInTheDocument();
});

test("Fix it opens the exact sentence of the opinion, and the report section", async () => {
  const opinion = { screen: "S15", item: "q4", sentence: 2 };
  const section = { screen: "S16", item: "opinion" };
  serve("launch", {
    check: finalCheck({
      passed: false,
      results: [
        checkResult({ key: "dates_cited", text: "A date", outcome: "failed", count: 1, fix: opinion, fixes: [opinion] }),
        checkResult({ key: "sections_written", text: "A section", outcome: "failed", count: 1, fix: section, fixes: [section] }),
      ],
    }),
  });
  renderAt(url);
  const date = await screen.findByRole("listitem", { name: "A date" });
  expect(within(date).getByRole("link", { name: M["report.check.fix"]! })).toHaveAttribute("href", `/cases/${CASE_A}/opinion?q=q4&sentence=2`);
  expect(within(screen.getByRole("listitem", { name: "A section" })).getByRole("link", { name: M["report.check.fix"]! })).toHaveAttribute("href", `/cases/${CASE_A}/report?item=opinion`);
});

test("what the court requires is ticked here, on the check that asks for it", async () => {
  const fix = { screen: "S16", item: "checklist" };
  const items = checklistItems("launch");
  const { sent, record } = serve("launch", { check: finalCheck({ passed: false, results: [checkResult({ key: "required_contents_present", source: "pack", text: "Every part the court asks for", outcome: "failed", count: 1, fix, fixes: [fix] })] }) });
  server.use(http.patch("/v1/cases/:caseId/report/settings", async ({ request }) => (await record(request), json(settingsOut({ addressed: [items[0]!.key], version: 4 })))));
  const { user } = renderAt(url);
  const card = await screen.findByRole("listitem", { name: "Every part the court asks for" });
  const boxes = await within(card).findAllByRole("checkbox");
  expect(boxes).toHaveLength(items.length);
  await user.click(boxes[0]!);
  await waitFor(() => expect(sent).toContainEqual({ method: "PATCH", path: `/v1/cases/${CASE_A}/report/settings`, body: { addressed: [items[0]!.key] }, ifMatch: '"3"' }));
  expect(boxes[0]).toBeChecked();
});

test("changed declaration wording is read and acknowledged on the check screen", async () => {
  let acknowledged = false;
  serve("launch", { check: finalCheck({ passed: false, results: [checkResult({ key: "declaration_acknowledged", text: null, outcome: "failed", count: 1 })] }) });
  server.use(http.post("/v1/cases/:caseId/report/declarations/acknowledge", () => ((acknowledged = true), json({ acknowledged: "1" }))));
  const { user } = renderAt(url);
  await user.click(await screen.findByRole("button", { name: M["report.sign.acknowledge"]! }));
  expect(await screen.findByText(M["report.sign.acknowledged_check"]!)).toBeInTheDocument();
  expect(acknowledged).toBe(true);
});

test("an out-of-date check asks to be run again, and changed declaration wording is flagged", async () => {
  serve("launch", { check: finalCheck({ current: false, declaration_changed: true }) });
  renderAt(url);
  expect(await screen.findByText(M["report.check.out_of_date"]!)).toBeInTheDocument();
  expect(screen.getByText(M["report.check.declaration_changed"]!)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^Sign and send to the / })).toBeNull();
});

test("tone and expertise warnings are places in the report, with the flagged words, and nothing to accept", async () => {
  const warning = { paragraph_id: PARA, para_no: 14, section: "opinion", question_id: null, type: "loaded_language", words: "clearly negligent" };
  serve("launch", { check: finalCheck({ warnings: [warning] }) });
  renderAt(url);
  const list = await screen.findByRole("region", { name: M["report.check.warnings"]! });
  expect(within(list).getByText(M["report.check.warning.loaded_language"]!)).toBeInTheDocument();
  expect(within(list).getByText(`Section ${sectionLabel("launch", "opinion")}, paragraph 14`)).toBeInTheDocument();
  expect(within(list).getByText("clearly negligent")).toBeInTheDocument();
  // Rule 1 (FR-23): it points at the expert's own words and never offers others, nor a way to swap them.
  const item = within(list).getByText("clearly negligent").closest("li")!;
  expect([...item.querySelectorAll("p")].map((p) => p.textContent)).toEqual([
    M["report.check.warning.loaded_language"], `Section ${sectionLabel("launch", "opinion")}, paragraph 14`, "clearly negligent",
  ]);
  expect(within(list).queryAllByRole("textbox")).toEqual([]);
  expect(list.textContent).not.toMatch(/instead|replace|try saying|better/i);
  for (const button of within(list).queryAllByRole("button")) expect(button.textContent).not.toMatch(/accept|apply|use|change/i);
});

test("asking a colleague is never called a spot check, which is another check on this screen (FR-16)", () => {
  expect(M["report.check.spot"]).toBe("Ask a colleague to check 10 facts");
  const said = Object.entries(M).filter(([key, text]) => /^report\.(check\.spot|spot)/.test(key) && /spot.?check/i.test(text));
  expect(said).toEqual([]);
});

test("a colleague spot-check sends the email, shows the link once and says the code goes by email", async () => {
  const sent: unknown[] = [];
  serve("launch", { check: finalCheck() });
  server.use(
    http.post("/v1/cases/:caseId/spot-checks", async ({ request }) => {
      sent.push(await request.json());
      return json({ id: "d1", token: "tok-123", fact_count: 10, expires_at: "2026-10-25T10:00:00Z" }, 201);
    }),
  );
  const { user } = renderAt(url);
  await user.click(await screen.findByRole("button", { name: M["report.check.spot"]! }));
  await user.type(await screen.findByLabelText(M["report.check.spot_email"]!), "colleague@example.test");
  await user.click(screen.getByRole("button", { name: M["report.check.spot_send"]! }));
  expect(await screen.findByText(M["report.check.spot_sent"]!)).toBeInTheDocument();
  expect(screen.getByText(`Link: ${window.location.origin}/spot-check/tok-123`)).toBeInTheDocument();
  expect(sent).toEqual([{ reviewer_email: "colleague@example.test" }]);
  expect(screen.queryByText(/tok-123/, { selector: "a" })).toBeNull();
});

test("past spot-checks show who answered, what they agreed with and any facts they disagreed with", async () => {
  const answered = spotOut({
    responded_at: "2026-10-19T10:00:00Z",
    responses: [
      { fact_id: "f1", agrees: true, reason: null },
      { fact_id: "f2", agrees: false, reason: "The page says 14 not 41" },
    ],
  });
  serve("launch", { check: finalCheck(), spots: [answered, spotOut({ id: "d2", reviewer_email: "waiting@example.test" }), spotOut({ id: "d3", reviewer_email: "locked@example.test", locked: true })] });
  const { user } = renderAt(url);
  await user.click(await screen.findByRole("button", { name: M["report.check.spot"]! }));
  expect(await screen.findByText("colleague@example.test: 1 of 2 facts agreed")).toBeInTheDocument();
  expect(screen.getByText("The page says 14 not 41", { exact: false })).toBeInTheDocument();
  expect(screen.getByText("Waiting for waiting@example.test")).toBeInTheDocument();
  expect(screen.getByText("locked@example.test: locked after wrong codes")).toBeInTheDocument();
  await waitFor(() => expect(screen.queryByText(/token/i)).toBeNull());
});

test("a served report refused by the final check points to the supplementary report", async () => {
  serve("launch", { check: null });
  server.use(http.post("/v1/cases/:caseId/report/final-check", () => apiError(409, "served_use_supplementary")));
  const { user } = renderAt(url);
  await user.click(await screen.findByRole("button", { name: M["report.check.run"]! }));
  expect(await screen.findByRole("link", { name: t("errors.served_use_supplementary_action") })).toHaveAttribute("href", `/cases/${CASE_A}/correct-report`);
});

test("a check or warning named after a fact kind uses the pack's word for it", async () => {
  const kind = (casePack("launch").fact_kinds as Array<{ key: string; label: string }>)[0]!;
  serve("launch", { check: finalCheck({ passed: false, results: [checkResult({ key: kind.key, outcome: "failed", text: null, count: 1 })] }) });
  renderAt(url);
  expect(await screen.findByText(kind.label)).toBeInTheDocument();
});

test("the review-scope checks have plain names and explanations, and the spot check leads to the reader", async () => {
  const fix = { screen: "S09", item: "spot_check" };
  serve("launch", {
    check: finalCheck({
      passed: false,
      results: [
        checkResult({ key: "review_scope_stated", text: null }),
        checkResult({ key: "spot_check_done", text: null, outcome: "failed", count: 1, fix, fixes: [fix] }),
      ],
    }),
  });
  const { user } = renderAt(url);
  expect(await screen.findByText(M["report.check.name.spot_check_done"]!)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "See what passed" }));
  expect(screen.getByText(t("report.check.explain.spot_check_done", { size: 100 }))).toBeInTheDocument();
  expect(screen.getByText(M["report.check.name.review_scope_stated"]!)).toBeInTheDocument();
});

test("a part the build can find is not a tick: a missing one links to its section", async () => {
  const fix = { screen: "S16", item: "summary" };
  const items = [
    { key: "literature", text: "The literature relied on", text_key: null, done: false, automatic: false, section: null },
    { key: "summary", text: "A summary of the conclusions reached", text_key: null, done: false, automatic: true, section: "summary" },
    { key: "instructions", text: "The substance of the instructions", text_key: null, done: true, automatic: true, section: "instructions" },
  ];
  serve("launch", {
    report: reportOut("launch", { checklist: { rule_ref: "ref", items, done: 1, total: 3 } }),
    check: finalCheck({ passed: false, results: [checkResult({ key: "required_contents_present", source: "pack", text: "Every part the court asks for", outcome: "failed", count: 2, fix, fixes: [fix] })] }),
  });
  renderAt(url);
  const card = await screen.findByRole("listitem", { name: "Every part the court asks for" });
  const boxes = await within(card).findAllByRole("checkbox");
  expect(boxes).toHaveLength(1);
  expect(boxes[0]).toHaveAccessibleName("The literature relied on");
  expect(within(card).getByRole("link", { name: "Write: A summary of the conclusions reached" })).toHaveAttribute("href", `/cases/${CASE_A}/report?item=summary`);
  expect(within(card).queryByText("The substance of the instructions")).toBeNull();
});

test("ticking court parts quickly keeps every tick and shows no error (N-043)", async () => {
  const items = checklistItems("launch").slice(0, 3);
  const fix = { screen: "S16", item: "final-check" };
  serve("launch", { check: finalCheck({ passed: false, results: [checkResult({ key: "required_contents_present", source: "pack", text: "Every part the court asks for", outcome: "failed", count: 1, fix, fixes: [fix] })] }) });
  // A server that behaves as the real one: a save from an older version is refused.
  let saved = settingsOut();
  server.use(
    http.patch("/v1/cases/:caseId/report/settings", async ({ request }) => {
      const body = (await request.json()) as { addressed: string[] };
      if (request.headers.get("if-match") !== `"${saved.version}"`) return apiError(412, "stale");
      saved = settingsOut({ addressed: body.addressed, version: saved.version + 1 });
      const answer = saved;
      await delay(50); // the next tick lands before this save's answer does
      return json(answer);
    }),
  );
  const { user } = renderAt(url);
  const card = await screen.findByRole("listitem", { name: "Every part the court asks for" });
  const boxes = await within(card).findAllByRole("checkbox");
  await user.click(boxes[0]!);
  await user.click(boxes[1]!);
  await user.click(boxes[2]!);
  await waitFor(() => expect(saved.addressed).toEqual(items.map((i) => i.key)));
  for (const box of boxes.slice(0, 3)) expect(box).toBeChecked();
  await act(() => delay(200));
  expect(card.textContent).not.toMatch(/went wrong/i);
});

test("Check my report on Your report runs the check, not only opens the screen (N-024)", async () => {
  serve("launch", { check: null });
  let asked: string | null = null;
  server.use(http.post("/v1/cases/:caseId/report/final-check", ({ request }) => ((asked = new URL(request.url).search), json({ job_id: "j" }, 202))));
  const { user } = renderAt(`/cases/${CASE_A}/report`);
  await user.click(await screen.findByRole("link", { name: M["report.report.final_check"]! }));
  await waitFor(() => expect(asked).toBe("?build=true"));
  expect(await screen.findByText(M["report.check.running"]!)).toBeInTheDocument();
});

test("an out-of-date result is run again without asking (N-024)", async () => {
  serve("launch", { check: finalCheck({ current: false }) });
  let runs = 0;
  server.use(http.post("/v1/cases/:caseId/report/final-check", () => ((runs += 1), json({ job_id: "j" }, 202))));
  renderAt(url);
  expect(await screen.findByText(M["report.check.running"]!)).toBeInTheDocument();
  expect(runs).toBe(1);
});

test("a failed or unchecked card does not claim the thing is done (N-024)", async () => {
  serve("launch", { check: finalCheck({ passed: false, results: [
    checkResult({ key: "all_pages_read", outcome: "failed", count: 1, text: "Every page read by you" }),
    checkResult({ key: "age_consistent", outcome: "not_run", code: "no_date_of_birth", text: "Ages agree with the date of birth" }),
  ] }) });
  renderAt(url);
  const failed = await screen.findByRole("listitem", { name: "Every page read by you" });
  expect(failed.textContent).toContain("Still to fix: Every page read by you");
  const unchecked = screen.getByRole("listitem", { name: "Ages agree with the date of birth" });
  expect(unchecked.textContent).toContain("Not checked: Ages agree with the date of birth");
  // A-14: this one never resolves by itself, so it says what to do.
  expect(within(unchecked).getByText(/check any age in your report yourself/i)).toBeInTheDocument();
});

test("a warning names the paragraph by its number within the section (A-13)", async () => {
  serve("launch", {
    check: finalCheck({ warnings: [{ paragraph_id: PARA, para_no: 14, section: "opinion", type: "uncited_fact", words: "BP was high", start: 0, end: 11 } as never] }),
    paragraphs: [{ para_no: 13, section: "opinion", text: "a", question_id: null }, { para_no: 14, section: "opinion", text: "b", question_id: null }],
  });
  renderAt(url);
  expect(await screen.findByText(`Section ${sectionLabel("launch", "opinion")}, paragraph 2`)).toBeInTheDocument();
});

test("the run asked for by the link is not asked for again from history (R4-05)", async () => {
  serve("launch", { check: finalCheck() });
  let runs = 0;
  server.use(http.post("/v1/cases/:caseId/report/final-check", () => ((runs += 1), json({ job_id: "j" }, 202))));
  const { user, router } = renderAt(`/cases/${CASE_A}/report`);
  await user.click(await screen.findByRole("link", { name: M["report.report.final_check"]! }));
  await waitFor(() => expect(runs).toBe(1));
  // A reload or Back reads the history entry again: it must no longer ask for a run.
  await waitFor(() => expect(router.state.location.state).toBeNull());
  expect(runs).toBe(1);
});

test("nobody without report.build has the check run for them (R4-05)", async () => {
  serve("launch", { check: finalCheck({ current: false }), actions: [] });
  let runs = 0;
  server.use(http.post("/v1/cases/:caseId/report/final-check", () => ((runs += 1), json({ job_id: "j" }, 202))));
  renderAt(url);
  expect(await screen.findByText(M["report.check.out_of_date"]!)).toBeInTheDocument();
  await act(() => delay(50));
  expect(runs).toBe(0);
});

test.each([
  ["no_date_of_birth", /no date of birth in the case details/i],
  ["fact_undated", /states an age has no date/i],
])("the age card says which date is missing: %s (A-14)", async (code, said) => {
  serve("launch", { check: finalCheck({ passed: true, results: [
    checkResult({ key: "age_consistent", outcome: "not_run", code, text: "Ages agree with the date of birth" }),
  ] }) });
  renderAt(url);
  const card = await screen.findByRole("listitem", { name: "Ages agree with the date of birth" });
  expect(within(card).getByText(said)).toBeInTheDocument();
});

describe("the focused review's checks (decision 0048)", () => {
  const pages = (from: number, count: number) => Array.from({ length: count }, (_, i) => ({ screen: "S09", item: String(from + i) }));
  const failing = (over: Parameters<typeof checkResult>[0]) => finalCheck({ passed: false, results: [checkResult({ text: null, outcome: "failed", count: 1, ...over })] });
  const card = (key: string) => screen.findByRole("listitem", { name: M[`report.check.name.${key}`]! });

  test("a draft made with older wording says that, not that the expert changed something (FR-08)", async () => {
    const fix = { screen: "S16", item: "build" };
    serve("launch", { check: failing({ key: "draft_current", code: "older_wording", fix, fixes: [fix] }) });
    renderAt(url);
    const row = await card("draft_current");
    expect(within(row).getByText(M["report.check.explain.draft_current.older_wording"]!)).toBeInTheDocument();
    expect(within(row).queryByText(M["report.check.explain.draft_current"]!)).toBeNull();
    expect(M["report.check.out_of_date"]).not.toMatch(/^Your report has changed/); // it may be our wording that changed
  });

  test("the entries that must be read are called what the reading screens call them", () => {
    expect(M["report.check.name.core_read_in_full"]).toBe("You have read every entry you must read in full");
    for (const key of ["", ".pages_unlisted"]) expect(M[`report.check.explain.core_read_in_full${key}`]).toMatch(/^There are entries you must read in full whatever your issues are\./);
    expect(M["report.check.explain.core_read_in_full.sort_again_needed"]).toContain("the dates you will read in full");
  });

  test("words unticked for the expert are said in plain words, with what to do (R9-04)", () => {
    expect(M["report.check.name.words_confirmed"]).toBe("You have confirmed the words we use to sort your records");
    expect(M["report.check.explain.words_confirmed"]).toBe(
      "We unticked some suggested words that had been ticked for you. Your report still uses the old words until you confirm again. Choose “Check your issues”, tick the words you want, then confirm.",
    );
    expect(M["report.check.fix_issues"]).toBe("Check your issues");
  });

  test.each<PackRun>(["launch", "fixture"])("a check put right on the issues screen has a link that says so, there and before signing (%s)", async (run) => {
    const fix = { screen: "issues", item: "confirm" };
    serve(run, { check: failing({ key: "words_confirmed", fix, fixes: [fix] }) });
    const { container, unmount } = renderAt(url);
    expect(within(await card("words_confirmed")).getByRole("link", { name: M["report.check.fix_issues"]! })).toHaveAttribute("href", `/cases/${CASE_A}/issues`);
    expect(screen.queryByRole("link", { name: M["report.check.fix"]! })).toBeNull();
    if (run === "fixture") expect(document.body.textContent).not.toMatch(launchWords());
    expect(await axeViolations(container)).toEqual([]);
    unmount();
    renderAt(`/cases/${CASE_A}/sign`);
    for (const link of await screen.findAllByRole("link", { name: M["report.check.fix_issues"]! })) expect(link).toHaveAttribute("href", `/cases/${CASE_A}/issues`);
    expect(screen.queryByRole("link", { name: M["report.check.fix"]! })).toBeNull();
  });

  test.each<PackRun>(["launch", "fixture"])("must-read entries show how many were read and a link to every page still to read (%s)", async (run) => {
    const fixes = pages(12, 3);
    serve(run, { check: failing({ key: "core_read_in_full", count: 3, checked: 1204, total: 1208, unit: "entry", fix: fixes[0], fixes }) });
    const { container, user } = renderAt(url);
    const row = await card("core_read_in_full");
    expect(within(row).getByText(M["report.check.explain.core_read_in_full"]!)).toBeInTheDocument();
    expect(within(row).getByText("1,204 of 1,208 entries")).toBeInTheDocument();
    expect(within(row).getByRole("link", { name: M["report.check.fix"]! })).toHaveAttribute("href", `/cases/${CASE_A}/read/12`);
    await user.click(within(row).getByText("See the 3 pages still to read"));
    const list = within(row).getByRole("list", { name: M["report.check.pages_label"]! });
    expect(within(list).getAllByRole("link").map((a) => [a.textContent, a.getAttribute("href")])).toEqual(
      [12, 13, 14].map((n) => [`Page ${n}`, `/cases/${CASE_A}/read/${n}`]),
    );
    if (run === "fixture") expect(document.body.textContent).not.toMatch(launchWords());
    expect(await axeViolations(container)).toEqual([]);
  });

  test("more pages than the list holds are said, not left out in silence", async () => {
    const fixes = pages(1, 50);
    serve("launch", { check: failing({ key: "core_read_in_full", count: 73, checked: 0, total: 90, unit: "entry", fix: fixes[0], fixes }) });
    const { user } = renderAt(url);
    const row = await card("core_read_in_full");
    await user.click(within(row).getByText("See the 73 pages still to read"));
    expect(within(within(row).getByRole("list", { name: M["report.check.pages_label"]! })).getAllByRole("link")).toHaveLength(50);
    expect(within(row).getByText("These are the first 50 of 73 pages. Read these, then check your report again to see the rest.")).toBeInTheDocument();
  });

  test("one page still to read needs no list: the one action opens it", async () => {
    const fixes = pages(7, 1);
    serve("launch", { check: failing({ key: "core_read_in_full", checked: 0, total: 1, unit: "entry", fix: fixes[0], fixes }) });
    renderAt(url);
    const row = await card("core_read_in_full");
    expect(within(row).getByText("0 of 1 entry")).toBeInTheDocument();
    expect(within(row).getAllByRole("link")).toHaveLength(1);
  });

  test.each([
    ["words_confirmed", null, { screen: "issues", item: "confirm" }, "/issues"],
    ["core_read_in_full", "pages_unlisted", { screen: "S09", item: "7" }, "/read/7"],
    ["core_read_in_full", "sorting", { screen: "S07", item: "processing" }, "/preparing"],
    ["core_read_in_full", "sort_again_needed", { screen: "issues", item: "confirm" }, "/issues"],
    ["spot_check_done", "sort_again_needed", { screen: "issues", item: "confirm" }, "/issues"],
    ["spot_check_done", "words_waiting", { screen: "S09", item: "spot_check" }, "/read/reading-order?group=none"],
    ["spot_check_done", null, { screen: "S09", item: "spot_check" }, "/read/reading-order?group=none"],
  ])("%s with the code %s says why and has one action, to the place that puts it right", async (key, code, fix, path) => {
    serve("launch", { check: failing({ key, code, fix, fixes: [fix] }) });
    renderAt(url);
    const row = await card(key);
    const words = t(`report.check.explain.${key}${code ? `.${code}` : ""}`, { size: 100 }, "");
    expect(words).toBeTruthy();
    expect(within(row).getByText(words)).toBeInTheDocument();
    const links = within(row).getAllByRole("link");
    expect(links).toHaveLength(1);
    expect(links[0]!.getAttribute("href")).toBe(`/cases/${CASE_A}${path}`);
  });

  test("an unfinished spot check says how many entries were marked", async () => {
    const fix = { screen: "S09", item: "spot_check" };
    serve("launch", { check: failing({ key: "spot_check_done", checked: 40, total: 100, unit: "entry", fix, fixes: [fix] }) });
    renderAt(url);
    expect(within(await card("spot_check_done")).getByText("40 of 100 entries")).toBeInTheDocument();
  });

  test("the number of entries to look at is the server's, not written into the words", async () => {
    const fix = { screen: "S09", item: "spot_check" };
    const check = failing({ key: "spot_check_done", checked: 0, total: 25, unit: "entry", fix, fixes: [fix] });
    serve("launch", { check: { ...check, spot_check_sample_size: 25 } });
    renderAt(url);
    expect(within(await card("spot_check_done")).getByText(/^Look at 25 entries with no link found/)).toBeInTheDocument();
    expect(Object.entries(M).filter(([key, text]) => key.includes("spot_check_done") && /\d/.test(text.replace(/{{.*?}}/g, "")))).toEqual([]);
  });

  test("the checks say what the reader says: entries with no link found", () => {
    const said = Object.entries(M).filter(([key]) => /^report\.check\.(name|explain)\.(core_read|spot_check|review_scope)/.test(key));
    expect(said.length).toBeGreaterThan(5);
    expect(said.filter(([, text]) => /spot.?check|sample|did not match/i.test(text))).toEqual([]);
    expect(M["report.check.name.spot_check_done"]).toMatch(/entries with no link found/);
  });

  test("the three checks keep the server's order: read, stated, spot check", async () => {
    const keys = ["core_read_in_full", "review_scope_stated", "spot_check_done"];
    serve("launch", { check: finalCheck({ results: keys.map((key) => checkResult({ key, text: null, checked: 5, total: 5, unit: "entry" })) }) });
    const { user } = renderAt(url);
    await user.click(await screen.findByRole("button", { name: "See what passed" }));
    const rows = within(screen.getByRole("list", { name: M["report.check.passed"]! })).getAllByRole("listitem");
    expect(rows.map((r) => r.getAttribute("aria-label"))).toEqual(keys.map((key) => M[`report.check.name.${key}`]));
    expect(within(rows[0]!).getByText("5 of 5 entries")).toBeInTheDocument();
  });
});

describe("pages still to read when every page has to be read (FR-05)", () => {
  const check = (over: Parameters<typeof checkResult>[0]) =>
    finalCheck({ passed: false, results: [checkResult({ key: "all_pages_read", text: null, outcome: "failed", unit: "page", ...over })] });
  // 51 of 900 pages read, one of the unread pages also has to be typed in, and the report has to be built again:
  // the server names 853 places to go, but 849 pages are still to read.
  const fixes = [{ screen: "S09", item: "27" }, { screen: "S10", item: "27" }];

  test("the card counts pages the way the reader does, never the places to fix", async () => {
    serve("launch", { check: check({ count: 853, checked: 51, total: 900, fix: fixes[0], fixes }) });
    renderAt(url);
    const card = await screen.findByRole("listitem", { name: M["report.check.name.all_pages_read"]! });
    expect(within(card).getByText("51 of 900 pages read. 849 to go.")).toBeInTheDocument();
    expect(card.textContent).not.toMatch(/853|found/);
  });

  test("with every page read it does not say pages are to go", async () => {
    serve("launch", { check: check({ count: 1, checked: 900, total: 900, fix: { screen: "S10", item: "27" }, fixes: [{ screen: "S10", item: "27" }] }) });
    renderAt(url);
    const card = await screen.findByRole("listitem", { name: M["report.check.name.all_pages_read"]! });
    expect(card.textContent).not.toMatch(/to go/);
  });
});

describe("whether the check made a new draft (ROUGH-016)", () => {
  /** Opens the check from Your report; the server answers with `after` once the job is done. */
  const openAndFinish = async (after: Partial<ReturnType<typeof finalCheck>>) => {
    serve("launch", { check: finalCheck() });
    let ran = false;
    server.use(
      http.post("/v1/cases/:caseId/report/final-check", () => ((ran = true), json({ job_id: "j" }, 202))),
      http.get("/v1/cases/:caseId/report/final-check/latest", () => json(ran ? finalCheck({ id: "f2222222-2222-4222-8222-222222222222", ...after }) : finalCheck())),
    );
    const { user } = renderAt(`/cases/${CASE_A}/report`);
    await user.click(await screen.findByRole("link", { name: M["report.report.final_check"]! }));
    expect(await screen.findByText("Checking your report. This usually takes a minute. If something in it has changed, we make a new draft first.")).toBeInTheDocument();
    await waitFor(() => expect(FakeEventSource.open()).toHaveLength(1));
    act(() => FakeEventSource.open()[0]!.emitJobs([liveJob({ id: "j", kind: "final_check", status: "running" })]));
    act(() => FakeEventSource.open()[0]!.emitJobs([liveJob({ id: "j", kind: "final_check", status: "done" })]));
    await waitFor(() => expect(screen.queryByText(/^Checking your report/)).toBeNull());
  };

  test("a new draft is named, with why it was made", async () => {
    await openAndFinish({ new_draft_no: 4 });
    expect(await screen.findByText("Your last draft was out of date, so we made a new one: Draft 4. This check is of Draft 4. Your earlier drafts are kept.")).toBeInTheDocument();
  });

  test("with nothing changed, no draft is mentioned", async () => {
    await openAndFinish({ new_draft_no: null });
    expect(await screen.findByRole("heading", { level: 1, name: M["report.sign.title_ready"]! })).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/new draft|last draft|earlier drafts|we made/i); // the sign panel names the version being signed
  });

  test("the first draft is not said to replace one", async () => {
    serve("launch", { check: finalCheck({ new_draft_no: 1 }) });
    renderAt(url);
    expect(await screen.findByText("We made Draft 1 of your report and checked it.")).toBeInTheDocument();
  });
});
