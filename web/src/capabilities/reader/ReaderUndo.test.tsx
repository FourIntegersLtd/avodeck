// Screen 09: a fact marked as correct can be taken back (decision 0042), and the step bar is told to
// count again after a page is marked as read and after every check (U-051).
import { screen, within } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import { onCaseProgressChanged } from "../../foundation/lib/caseProgress";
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
const checked = () => fact(1, { status: "verified", version: 3 });

function progressCalls(): string[] {
  const calls: string[] = [];
  onCaseProgressChanged((id) => calls.push(id));
  return calls;
}

test.each([launchPack, fixturePack])("Undo on a checked fact sends it back to be checked", async (pack) => {
  const api = mockReader(pack, { alreadyRead: true, facts: [checked()] });
  const calls = progressCalls();
  const { user } = renderAt(PATH);
  const c = await card();
  await user.click(within(c).getByRole("button", { name: "Undo" }));
  await vi.waitFor(() => expect(api.undos).toEqual([{ id: checked().id, ifMatch: '"3"' }]));
  expect(await within(await card()).findByRole("button", { name: "Correct" })).toBeVisible();
  expect(within(await card()).queryByRole("button", { name: "Undo" })).not.toBeInTheDocument();
  expect(calls).toContain(CASE_ID);
});

test.each(["suggested", "verified", "edited"] as const)("Undo on a fact marked not right shows it as it was: %s", async (before) => {
  const api = mockReader(launchPack, { alreadyRead: true, facts: [fact(1, { status: before, version: 3 })] });
  const { user } = renderAt(PATH);
  await user.click(within(await card()).getByRole("button", { name: "Not right" }));
  await user.click(within(await card()).getByRole("button", { name: "Mark as not right" }));
  await user.click(await screen.findByRole("button", { name: /Dr P consultation/ }));
  await user.click(await within(await card()).findByRole("button", { name: "Undo" }));
  await vi.waitFor(() => expect(api.undos).toEqual([{ id: checked().id, ifMatch: '"4"' }]));
  expect(api.verifies.map((v) => v.body.action)).toEqual(["not_right"]);
  expect(await within(await card()).findByRole("button", { name: "Not right" })).toBeVisible();
  expect(api.facts[0]!.status).toBe(before);
  expect(within(await card()).queryAllByRole("button", { name: "Correct" })).toHaveLength(before === "suggested" ? 1 : 0);
  expect(screen.queryByRole("button", { name: "Undo the last check" })).not.toBeInTheDocument();
});

test("a fact that something rests on says why it stays checked", async () => {
  const api = mockReader(launchPack, { alreadyRead: true, facts: [checked()] });
  api.verifyStatus = 409;
  api.verifyCode = "fact_relied_on";
  const { user } = renderAt(PATH);
  await user.click(within(await card()).getByRole("button", { name: "Undo" }));
  expect(await screen.findByText("This is used in your points or report, so it stays checked.")).toBeVisible();
});

test("a fact marked not right that cannot be put back shows no Undo", async () => {
  mockReader(launchPack, { alreadyRead: true, facts: [fact(1, { status: "rejected", can_undo_not_right: false }), fact(2)] });
  const { user } = renderAt(PATH);
  await user.click(await screen.findByRole("button", { name: /Dr P consultation/ }));
  expect(within(await card()).queryByRole("button", { name: "Undo" })).not.toBeInTheDocument();
});

test("Undo that is refused says there is nothing to undo", async () => {
  const api = mockReader(launchPack, { alreadyRead: true, facts: [checked()] });
  api.verifyStatus = 409;
  api.verifyCode = "nothing_to_undo";
  const { user } = renderAt(PATH);
  await user.click(within(await card()).getByRole("button", { name: "Undo" }));
  expect(await screen.findByText("This can't be undone: there is no record of it being marked as not right.")).toBeVisible();
});

test("Correct on a fact marked not right in another tab says to press Undo first", async () => {
  const api = mockReader(launchPack, { alreadyRead: true, facts: [fact(1)] });
  api.verifyStatus = 409;
  api.verifyCode = "undo_first";
  const { user } = renderAt(PATH);
  await user.click(within(await card()).getByRole("button", { name: "Correct" }));
  expect(await screen.findByText("You marked this as not right. Press Undo first, then check it.")).toBeVisible();
});

test("marking a page as read and checking a fact tell the step bar to count again", async () => {
  mockReader(launchPack, { facts: [fact(1)] });
  const calls = progressCalls();
  const { user } = renderAt(PATH);
  await user.click(await screen.findByRole("button", { name: "I've read this page" }));
  await vi.waitFor(() => expect(calls).toEqual([CASE_ID]));
  await user.click(within(await card()).getByRole("button", { name: "Correct" }));
  await vi.waitFor(() => expect(calls).toEqual([CASE_ID, CASE_ID]));
});
