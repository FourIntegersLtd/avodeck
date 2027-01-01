// S17 Final check with the review obligations: the pages still to read as links and a count, and "Still checking the
// pages" while the case is not reconciled. Nothing about an unread page but its number.
import { screen, within } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { CASE_A } from "../../test/fixtures";
import { axeViolations, renderAt } from "../../test/render";
import { launchWords } from "../setup/testing";
import { checkResult, finalCheck, serve, type PackRun } from "./testing";
import { REPORT_MESSAGES as M } from "./words";

const url = `/cases/${CASE_A}/final-check`;
const KEY = "obligations_read";
const places = (numbers: number[]) => numbers.map((n) => ({ screen: "S09", item: String(n) }));
const blocked = (numbers: number[]) => {
  const fixes = places(numbers);
  return finalCheck({ passed: false, results: [checkResult({ key: KEY, text: null, outcome: "failed", count: fixes.length, fix: fixes[0], fixes })] });
};
const processing = { screen: "S07", item: "processing" };
const waiting = () => finalCheck({ passed: false, results: [checkResult(), checkResult({ key: KEY, text: null, outcome: "failed", code: "still_checking", count: 1, fix: processing, fixes: [processing] })] });

describe.each<PackRun>(["launch", "fixture"])("under the %s packs", (run) => {
  test("the count and every page still to read, as links to the reader", async () => {
    serve(run, { check: blocked([3, 8]) });
    const { container, user } = renderAt(url);
    const row = await screen.findByRole("listitem", { name: M[`report.check.name.${KEY}`]! });
    expect(within(row).getByText(M[`report.check.explain.${KEY}`]!)).toBeInTheDocument();
    await user.click(within(row).getByText("See the 2 pages still to read"));
    const list = within(row).getByRole("list", { name: M["report.check.pages_label"]! });
    expect(within(list).getAllByRole("link").map((a) => [a.textContent, a.getAttribute("href")])).toEqual(
      [3, 8].map((n) => [`Page ${n}`, `/cases/${CASE_A}/read/${n}`]),
    );
    if (run === "fixture") expect(document.body.textContent).not.toMatch(launchWords());
    expect(await axeViolations(container)).toEqual([]);
  });

  test("while the case is not reconciled it says it is still checking the pages", async () => {
    serve(run, { check: waiting() });
    const { container } = renderAt(url);
    const row = await screen.findByRole("listitem", { name: M[`report.check.still.title`]! });
    expect(within(row).getByText(M["report.check.still.title"]!)).toBeInTheDocument();
    expect(within(row).getByText(M["report.check.still.body"]!)).toBeInTheDocument();
    expect(within(row).queryByText(M[`report.check.explain.${KEY}`]!)).toBeNull();
    expect(within(row).queryByText(M["report.check.pages_label"]!)).toBeNull();
    expect(screen.queryByRole("listitem", { name: M[`report.check.name.${KEY}`]! })).toBeNull();
    expect(screen.queryByText(M["report.check.not_run"]!)).toBeNull();
    expect(screen.queryByText(M["report.check.unchecked_title"]!)).toBeNull();
    if (run === "fixture") expect(document.body.textContent).not.toMatch(launchWords());
    expect(await axeViolations(container)).toEqual([]);
  });
});

const stopped = (fix: { screen: string; item: string }) =>
  finalCheck({ passed: false, results: [checkResult(), checkResult({ key: KEY, text: null, outcome: "failed", code: "checking_stopped", count: 1, fix, fixes: [fix] })] });

describe.each<[string, { screen: string; item: string }, string, string, string]>([
  ["the processing screen", processing, `report.check.explain.${KEY}.checking_stopped`, "Fix it", `/cases/${CASE_A}/preparing`],
  ["the issues, with no period set", { screen: "issues", item: "confirm" }, `report.check.explain.${KEY}.checking_stopped_issues`, "Check your issues", `/cases/${CASE_A}/issues`],
])("when nothing is working out the pages, it sends the expert to %s", (_, fix, key, link, path) => {
  test("one plain sentence and one link, never “still checking”", async () => {
    serve("launch", { check: stopped(fix) });
    const { container } = renderAt(url);
    const row = await screen.findByRole("listitem", { name: M[`report.check.name.${KEY}`]! });
    expect(M[key]).toBeTruthy();
    expect(within(row).getByText(M[key]!)).toBeInTheDocument();
    expect(within(row).getByRole("link", { name: link }).getAttribute("href")).toContain(path);
    expect(screen.queryByText(M["report.check.still.body"]!)).toBeNull();
    expect(await axeViolations(container)).toEqual([]);
  });
});

test("stopped says it may start again by itself, and what to do if it does not", () => {
  const said = M[`report.check.explain.${KEY}.checking_stopped`]!;
  expect(said).toContain("may start again by itself in a minute");
  expect(said).toContain("If it still says this");
  expect(said).not.toContain("nothing is working on it");
});

test("one page still to read is a count and one link", async () => {
  serve("launch", { check: blocked([7]) });
  const { user } = renderAt(url);
  const row = await screen.findByRole("listitem", { name: M[`report.check.name.${KEY}`]! });
  await user.click(within(row).getByText("See the page still to read"));
  expect(within(within(row).getByRole("list", { name: M["report.check.pages_label"]! })).getByRole("link")).toHaveTextContent("Page 7");
});

test("the waiting message uses the glossary's words", () => {
  expect(M["report.check.still.title"]).toBe("Still checking the pages");
});

test("before signing, a case not yet reconciled is said to be still checking the pages", async () => {
  serve("launch", { check: waiting() });
  renderAt(`/cases/${CASE_A}/sign`);
  const missing = await screen.findByRole("list", { name: M["report.sign.missing_intro"]! });
  expect(await within(missing).findByText(M["report.check.still.title"]!)).toBeInTheDocument();
  expect(screen.queryByText(M[`report.check.name.${KEY}`]!)).toBeNull();
  expect(M["report.check.still.body"]).not.toMatch(/still apply/);
});

test("more pages than the list holds are said, not left out in silence", async () => {
  const fixes = places(Array.from({ length: 50 }, (_, i) => i + 1));
  serve("launch", { check: finalCheck({ passed: false, results: [checkResult({ key: KEY, text: null, outcome: "failed", count: 73, fix: fixes[0], fixes })] }) });
  const { user } = renderAt(url);
  const row = await screen.findByRole("listitem", { name: M[`report.check.name.${KEY}`]! });
  await user.click(within(row).getByText("See the 73 pages still to read"));
  expect(within(within(row).getByRole("list", { name: M["report.check.pages_label"]! })).getAllByRole("link")).toHaveLength(50);
  expect(within(row).getByText("These are the first 50 of 73 pages. Read these, then check your report again to see the rest.")).toBeInTheDocument();
});

test("no words are left for a check that is gone", () => {
  expect(Object.keys(M).filter((key) => key.includes("core_read"))).toEqual([]);
});
