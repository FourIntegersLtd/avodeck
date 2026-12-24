// S17 as drawn on the board, without its score ring (FR-25: the title counts in words): one amber outlined card for each thing to fix, the
// passed checks as one list with their counts, and the colleague spot-check as a single link that opens its form.
import { screen, within } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { CASE_A } from "../../test/fixtures";
import { axeViolations, renderAt } from "../../test/render";
import { launchWords } from "../setup/testing";
import { checkResult, failedCheck, finalCheck, serve, type PackRun } from "./testing";
import { REPORT_MESSAGES as M } from "./words";

const url = `/cases/${CASE_A}/final-check`;

describe.each<PackRun>(["launch", "fixture"])("under the %s packs", (run) => {
  test("the title counts what passed in words, with no ring beside it (FR-25), and the screen is axe-clean", async () => {
    serve(run, { check: failedCheck() });
    const { container } = renderAt(url);
    expect(await screen.findByRole("heading", { level: 1, name: /^Final check/ })).toHaveTextContent("Final check: 1 to fix, 1 passed, 1 not checked yet");
    expect(screen.queryByRole("img", { name: /checks passed/ })).toBeNull();
    if (run === "fixture") expect(document.body.textContent).not.toMatch(launchWords());
    expect(await axeViolations(container)).toEqual([]);
  });
});

test("each thing to fix is an amber outlined card with an icon and a solid Fix it button", async () => {
  serve("launch", { check: failedCheck() });
  renderAt(url);
  const card = await screen.findByRole("listitem", { name: "Question 4 hasn't been answered yet." });
  expect(card.querySelector(".av-callout")).not.toBeNull();
  expect(card.querySelector(".rp-fix")).toBeNull();
  expect(card.querySelector(".av-icon-tile--amber")).not.toBeNull();
  const fix = within(card).getByRole("link", { name: M["report.check.fix"]! });
  expect(fix).toHaveClass("av-button--secondary");
});

test("a check that could not run shows in the same list with its own words", async () => {
  serve("launch", { check: failedCheck() });
  renderAt(url);
  const row = await screen.findByRole("listitem", { name: "The age agrees with the date of birth" });
  expect(within(row).getByText(M["report.check.not_run"]!)).toBeInTheDocument();
  expect(row.querySelector(".av-icon-tile--amber")).not.toBeNull();
});

test("the passed checks are one list with no heading card, and a count at the right", async () => {
  serve("launch", { check: finalCheck() });
  const { user } = renderAt(url);
  await user.click(await screen.findByRole("button", { name: "See what passed" }));
  const list = screen.getByRole("list", { name: M["report.check.passed"]! });
  const rows = within(list).getAllByRole("listitem");
  expect(rows).toHaveLength(2);
  expect(within(rows[1]!).getByText("214")).toHaveClass("av-mono");
  expect(screen.queryByRole("heading", { name: M["report.check.passed"]! })).toBeNull();
});

test("See what passed is a link-styled button", async () => {
  serve("launch", { check: finalCheck() });
  renderAt(url);
  expect(await screen.findByRole("button", { name: "See what passed" })).toHaveClass("av-text-link");
});

test("the spot-check is one link; its form opens only when asked for", async () => {
  serve("launch", { check: finalCheck() });
  const { user } = renderAt(url);
  const open = await screen.findByRole("button", { name: M["report.check.spot"]! });
  expect(open).toHaveClass("av-text-link");
  expect(screen.queryByLabelText(M["report.check.spot_email"]!)).toBeNull();
  await user.click(open);
  expect(await screen.findByLabelText(M["report.check.spot_email"]!)).toBeInTheDocument();
});

test("while something fails the bar says so, and Check my report is the way on", async () => {
  serve("launch", { check: failedCheck() });
  renderAt(url);
  expect(await screen.findByText("Fix 1 thing first")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: M["report.check.run"]! })).toBeInTheDocument();
});

test("a clean run offers Sign and send as the one main action, with an arrow", async () => {
  serve("launch", { check: finalCheck() });
  renderAt(url);
  const sign = await screen.findByRole("button", { name: /^Sign and send to the / });
  expect(sign.querySelector("svg")).not.toBeNull();
  expect(screen.getByRole("button", { name: M["report.check.run"]! })).toHaveClass("av-text-link");
});

test("each thing to fix has an explanation line: the pack's own words, else the screen's words for that check", async () => {
  const fix = { screen: "opinion", item: "q4" };
  serve("launch", {
    check: finalCheck({
      passed: false,
      results: [
        checkResult({ key: "questions_answered", source: "pack", outcome: "failed", count: 1, text: "Question 4 hasn't been answered yet.", explain: "Add a sentence saying the rest is for a specialist.", fix, fixes: [fix] }),
        checkResult({ key: "dates_cited", outcome: "failed", count: 1, text: "Every date has a page", fix, fixes: [fix] }),
        checkResult({ key: "no_such_check_here", outcome: "failed", count: 1, text: "Something new", fix, fixes: [fix] }),
      ],
    }),
  });
  renderAt(url);
  const pack = await screen.findByRole("listitem", { name: "Question 4 hasn't been answered yet." });
  expect(within(pack).getByText("Add a sentence saying the rest is for a specialist.")).toBeInTheDocument();
  const core = screen.getByRole("listitem", { name: "Every date has a page" });
  expect(within(core).getByText(M["report.check.explain.dates_cited"]!)).toBeInTheDocument();
  const unknown = screen.getByRole("listitem", { name: "Something new" });
  expect(unknown.querySelectorAll("p:not(.av-callout__title)")).toHaveLength(0);
});

test("a passed check's count carries its unit word, and a pair reads 'n of total'", async () => {
  serve("launch", {
    check: finalCheck({
      results: [
        checkResult({ key: "citations_resolve", text: "Every fact traced", checked: 214, unit: "fact" }),
        checkResult({ key: "quotes_verbatim", text: "Every quotation matches", checked: 1, unit: "quote" }),
        checkResult({ key: "all_pages_read", text: "Every page read", checked: 1231, total: 1231, unit: "page" }),
        checkResult({ key: "report_built", text: "Built" }),
      ],
    }),
  });
  const { user } = renderAt(url);
  await user.click(await screen.findByRole("button", { name: "See what passed" }));
  const rows = within(screen.getByRole("list", { name: M["report.check.passed"]! })).getAllByRole("listitem");
  expect(within(rows[0]!).getByText("214 facts")).toHaveClass("av-mono");
  expect(within(rows[1]!).getByText("1 quote")).toBeInTheDocument();
  expect(within(rows[2]!).getByText("1,231 of 1,231 pages")).toBeInTheDocument();
  expect(rows[3]!.querySelector(".av-mono")).toBeNull();
});
