// Screen 09's side panel (U-068, decided): three tabs, a closing card after the last page, and the small
// faults beside it (U-021, U-035, U-037). The highlight is an outline so handwriting stays readable.
import { readFileSync } from "node:fs";
import { screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { forgetPages } from "../../foundation/lib/pageImageCache";
import { launchPack } from "../../test/fixtures";
import { axeViolations, renderAt } from "../../test/render";
import { CASE_ID, fact } from "./testData";
import { mockReader, openTab } from "./testing";
import { forgetView } from "./viewer";
import "./index";

beforeEach(() => {
  forgetPages();
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:page"), revokeObjectURL: vi.fn() }));
});
afterEach(forgetView);

const PATH = `/cases/${CASE_ID}/read/118`;
const aside = () => screen.findByRole("complementary", { name: "What we found on this page" });

test("three tabs, opening on the facts of this page", async () => {
  mockReader(launchPack, { alreadyRead: true });
  const { user, container } = renderAt(PATH);
  const side = await aside();
  const tabs = within(side).getByRole("group", { name: "Beside the page" });
  expect(within(tabs).getAllByRole("button").map((b) => b.textContent)).toEqual(["On this page", "My notes", "My clips"]);
  expect(within(tabs).getByRole("button", { name: "On this page" })).toHaveAttribute("aria-pressed", "true");
  expect(await within(side).findByRole("article", { name: /Dr P consultation/ })).toBeVisible();
  expect(within(side).queryByRole("button", { name: "Add a note" })).not.toBeInTheDocument();
  expect(within(side).queryByRole("region", { name: "Clips" })).not.toBeInTheDocument();
  await openTab(user, "My notes");
  expect(within(side).queryByRole("article", { name: /Dr P consultation/ })).not.toBeInTheDocument();
  await user.click(await within(side).findByRole("button", { name: "Add a note" }));
  expect(within(side).getByRole("textbox", { name: "Your note on this page" })).toBeVisible();
  expect(await axeViolations(container)).toEqual([]);
});

test("the clips tab has no heading over nothing and says how to make one", async () => {
  mockReader(launchPack, { alreadyRead: true });
  const { user } = renderAt(PATH);
  await openTab(user, "My clips");
  const tray = await screen.findByRole("region", { name: "Clips" });
  expect(within(tray).queryByRole("heading")).not.toBeInTheDocument();
  expect(within(tray).getByText("No clips yet. Choose More, then Clip, to keep part of a page.")).toBeVisible();
});

test("after the last page is read a closing card points to the timeline", async () => {
  mockReader(launchPack, { alreadyRead: true, progress: { read: 10, total: 10, seconds_left: 0 } });
  renderAt(PATH);
  expect(await screen.findByText("All 10 pages read.")).toBeVisible();
  expect(screen.getByRole("link", { name: "Next: see the timeline" })).toHaveAttribute("href", `/cases/${CASE_ID}/timeline`);
  expect(screen.getByRole("progressbar", { name: "Pages you've read: 10 of 10. You've read every page." })).toBeInTheDocument();
});

test("with pages still to read there is no closing card and the bar does not claim them all (U-021)", async () => {
  mockReader(launchPack, { alreadyRead: true });
  renderAt(PATH);
  expect(await screen.findByRole("progressbar", { name: "Pages you've read: 3 of 10." })).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: "Next: see the timeline" })).not.toBeInTheDocument();
});

test("a page-number message goes away at the next thing done (U-037)", async () => {
  mockReader(launchPack, { facts: [fact(1)] });
  const { user } = renderAt(PATH);
  const box = await screen.findByRole("textbox", { name: "Go to page" });
  await user.clear(box);
  await user.type(box, "abc{Enter}");
  expect(await screen.findByText("Type a page number, for example 40.")).toBeVisible();
  await user.click(screen.getByRole("button", { name: "I've read this page" }));
  await waitFor(() => expect(screen.queryByText("Type a page number, for example 40.")).not.toBeInTheDocument());
});

test("the marked words are outlined, not filled, so handwriting stays readable", () => {
  const css = readFileSync("src/capabilities/reader/reader.css", "utf8");
  for (const rule of [/\.rd-mark \{[^}]*\}/, /\.rd-mark--focus \{[^}]*\}/]) {
    const block = css.match(rule)![0];
    expect(block).toContain("outline:");
    expect(block).not.toContain("background");
  }
});
