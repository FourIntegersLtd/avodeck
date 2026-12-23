// Screen 09, the reader rows of the 23 Dec re-audit: one tab stop for the words (A-09), a note can be
// deleted (A-09), ordinary links are not in the warning colour (A-09), the headings on a suggestion say
// whose sorting they are and the row uses one typeface (A-10), and a check can be taken back at once (U-068).
import { readFileSync } from "node:fs";
import { screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import { forgetPages } from "../../foundation/lib/pageImageCache";
import { fixturePack, launchPack } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { CASE_ID, fact } from "./testData";
import { mockReader } from "./testing";
import "./index";

beforeEach(() => {
  forgetPages();
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:page"), revokeObjectURL: vi.fn() }));
});

const PATH = `/cases/${CASE_ID}/read/118`;
const card = () => screen.findByRole("article", { name: /Dr P consultation/ });
const word = (name: string) => screen.getByRole("button", { name });

test.each([launchPack, fixturePack])("the page's words are one tab stop, and the arrows move between them", async (pack) => {
  mockReader(pack, { alreadyRead: true });
  const { user } = renderAt(PATH);
  await user.click(within(await card()).getByRole("button", { name: "Change a detail" }));
  await waitFor(() => expect(word("visit")).toBeVisible());
  const words = [...document.querySelectorAll<HTMLElement>(".rd-word")];
  expect(words.filter((b) => b.tabIndex === 0)).toHaveLength(1);
  words[0]!.focus();
  await user.keyboard("{ArrowRight}");
  expect(document.activeElement).toBe(words[1]);
  expect(words.filter((b) => b.tabIndex === 0)).toEqual([words[1]]);
  await user.keyboard("{ArrowLeft}");
  expect(document.activeElement).toBe(words[0]);
});

test("a saved note can be deleted, keeping the bookmark, and saved again from the box", async () => {
  const api = mockReader(launchPack, { alreadyRead: true, notes: [{ page_no: 118, bookmarked: true, note: "Ask about this" }] });
  const { user } = renderAt(PATH);
  await user.click(await screen.findByRole("radio", { name: "My notes" }));
  await user.click(await screen.findByRole("button", { name: "Your note on this page" }));
  await user.click(screen.getByRole("button", { name: "Delete note" }));
  await waitFor(() => expect(api.noteSaves.map((s) => s.body)).toEqual([{ bookmarked: true, note: "" }]));
  expect(await screen.findByText("Note deleted. Press Save note to keep it after all.")).toBeVisible();
  expect(screen.getByLabelText("Your note on this page")).toHaveValue("Ask about this");
  expect(screen.queryByRole("button", { name: "Delete note" })).not.toBeInTheDocument();
});

test("only the pages we couldn't read are linked in the warning colour", async () => {
  mockReader(launchPack, { alreadyRead: true });
  renderAt(PATH);
  expect(await screen.findByRole("link", { name: /couldn.t read/ })).toHaveClass("rd-hard--warn");
  expect(screen.getByRole("link", { name: "Read by transcript" })).not.toHaveClass("rd-hard--warn");
});

test.each([launchPack, fixturePack])("headings on a suggestion say they are Avodeck's sorting", async (pack) => {
  mockReader(pack, { alreadyRead: true, facts: [fact(1, { fields: { clinician_name: "Dr P", history: "Seen" } })] });
  renderAt(PATH);
  expect(within(await card()).getByText("Avodeck sorted these under headings. Check them against the page.")).toBeVisible();
});

test("the line above each suggestion uses the same typeface as the screen", () => {
  const css = readFileSync("src/capabilities/reader/reader.css", "utf8");
  expect(/\.rd-row__meta \{[^}]*\}/.exec(css)![0]).not.toContain("--font-mono");
});

test("straight after marking as correct, the check can be taken back without opening the row", async () => {
  const api = mockReader(launchPack, { alreadyRead: true, facts: [fact(1), fact(2)] });
  const { user } = renderAt(PATH);
  await user.click(within(await card()).getByRole("button", { name: "Correct" }));
  await user.click(await screen.findByRole("button", { name: "Undo the last check" }));
  await waitFor(() => expect(api.undos.map((u) => u.id)).toEqual([fact(1).id]));
  await waitFor(() => expect(screen.queryByRole("button", { name: "Undo the last check" })).not.toBeInTheDocument());
});
