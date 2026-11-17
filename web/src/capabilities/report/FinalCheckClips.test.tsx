// S17 with pictures in the report (decision 0040): a picture cut from a page you have not read is a warning, never a
// block, so it is shown apart from what failed and does not stop signing. A picture that cannot be opened is a failure.
import { screen, within } from "@testing-library/react";
import { expect, test } from "vitest";
import { CASE_A } from "../../test/fixtures";
import { axeViolations, renderAt } from "../../test/render";
import { checkResult, finalCheck, serve } from "./testing";
import { REPORT_MESSAGES as M } from "./words";

const url = `/cases/${CASE_A}/final-check`;
const unread = checkResult({ key: "clips_read", outcome: "warning", count: 1, text: null, fix: { screen: "S09", item: "118" }, fixes: [{ screen: "S09", item: "118" }] });

test("a picture from an unread page is shown as worth a look, with a way to the page, and signing stays open", async () => {
  serve("launch", { check: finalCheck({ results: [checkResult(), unread] }) });
  const { container } = renderAt(url);
  expect(await screen.findByRole("heading", { level: 1, name: M["report.check.title_ok"]! })).toBeInTheDocument();
  const group = screen.getByRole("region", { name: M["report.check.warned"]! });
  const row = within(group).getByRole("listitem", { name: M["report.check.name.clips_read"]! });
  expect(within(row).getByText(M["report.check.explain.clips_read"]!)).toBeInTheDocument();
  expect(within(row).getByRole("link", { name: M["report.check.fix"]! })).toHaveAttribute("href", `/cases/${CASE_A}/read/118`);
  expect(screen.getByRole("link", { name: M["report.check.sign"]! })).toBeInTheDocument();
  expect(await axeViolations(container)).toEqual([]);
});

test("without a warning there is no worth-a-look group", async () => {
  serve("launch", { check: finalCheck() });
  renderAt(url);
  await screen.findByRole("heading", { level: 1, name: M["report.check.title_ok"]! });
  expect(screen.queryByRole("region", { name: M["report.check.warned"]! })).toBeNull();
});

test("a picture that cannot be opened fails the check, names the screen to fix and blocks signing", async () => {
  const bad = checkResult({ key: "clips_resolve", outcome: "failed", count: 1, text: null, explain: null, fix: { screen: "S16", item: "findings" }, fixes: [{ screen: "S16", item: "findings" }] });
  serve("launch", { check: finalCheck({ passed: false, results: [checkResult(), bad] }) });
  renderAt(url);
  const row = await screen.findByRole("listitem", { name: M["report.check.name.clips_resolve"]! });
  expect(within(row).getByText(M["report.check.explain.clips_resolve"]!)).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: M["report.check.sign"]! })).toBeNull();
});

test("with pictures switched off and a picture line left in, the check says to delete the line or ask for pictures to be switched on", async () => {
  const off = checkResult({ key: "clips_resolve", outcome: "failed", code: "clips_off", count: 1, text: null, explain: null, fix: { screen: "S16", item: "findings" }, fixes: [{ screen: "S16", item: "findings" }] });
  serve("launch", { check: finalCheck({ passed: false, results: [checkResult(), off] }) });
  renderAt(url);
  const row = await screen.findByRole("listitem", { name: M["report.check.name.clips_resolve"]! });
  expect(within(row).getByText(M["report.check.explain.clips_resolve.clips_off"]!)).toBeInTheDocument();
  expect(within(row).queryByText(M["report.check.explain.clips_resolve"]!)).toBeNull();
  expect(screen.queryByRole("link", { name: M["report.check.sign"]! })).toBeNull();
});
