// Screen 09: "These are all right" checks one set of results on the page in one press (decision 0041).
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
const NAME = "These are all right";
const PACKS = [
  { pack: launchPack, kind: "result" },
  { pack: fixturePack, kind: "measurement" },
];

test.each(PACKS)("one press checks a set of results, naming each one", async ({ pack, kind }) => {
  const api = mockReader(pack, { alreadyRead: true, facts: [fact(1, { kind }), fact(2, { kind, version: 4 })] });
  const calls: string[] = [];
  onCaseProgressChanged((id) => calls.push(id));
  const { user } = renderAt(PATH);
  await user.click(await screen.findByRole("button", { name: NAME }));
  await vi.waitFor(() =>
    expect(api.sets).toEqual([{ page: 118, facts: [{ id: fact(1).id, version: 1 }, { id: fact(2).id, version: 4 }] }]),
  );
  await vi.waitFor(() => expect(screen.queryByRole("button", { name: NAME })).not.toBeInTheDocument());
  expect(calls).toContain(CASE_ID);
});

test("results of two dates are two sets, and other kinds are checked one at a time", async () => {
  const api = mockReader(launchPack, {
    alreadyRead: true,
    facts: [
      fact(1, { kind: "result" }),
      fact(2, { kind: "result" }),
      fact(3, { kind: "result", event_date: "2023-01-01" }),
      fact(4),
      fact(5),
    ],
  });
  const { user } = renderAt(PATH);
  await user.click(await screen.findByRole("button", { name: NAME }));
  await vi.waitFor(() => expect(api.sets[0]?.facts.map((f) => f.id)).toEqual([fact(1).id, fact(2).id]));
  expect(screen.queryByRole("button", { name: NAME })).not.toBeInTheDocument();
});

test("a set the server refuses says so and stays unchecked", async () => {
  const api = mockReader(launchPack, { alreadyRead: true, facts: [fact(1, { kind: "result" }), fact(2, { kind: "result" })] });
  api.verifyStatus = 422;
  api.verifyCode = "not_in_page";
  const { user } = renderAt(PATH);
  await user.click(await screen.findByRole("button", { name: NAME }));
  expect(await screen.findByText("These could not be checked together. Check them one at a time.")).toBeVisible();
  expect(screen.getByRole("button", { name: NAME })).toBeVisible();
});

test("a result whose date needs checking is not among those that are all right", async () => {
  const api = mockReader(launchPack, {
    alreadyRead: true,
    facts: [fact(1, { kind: "result" }), fact(2, { kind: "result" }), fact(3, { kind: "result", date_basis: "please_check" })],
  });
  const { user } = renderAt(PATH);
  await user.click(await screen.findByRole("button", { name: NAME }));
  await vi.waitFor(() => expect(api.sets[0]?.facts.map((f) => f.id)).toEqual([fact(1).id, fact(2).id]));
});

test("a result the reading marked says what to look at, stays out of the set, and keeps its words when changed", async () => {
  const kind = "result";
  mockReader(launchPack, { alreadyRead: true, facts: [fact(1, { kind, needs_recheck: true }), fact(2, { kind })] });
  const { user } = renderAt(PATH);
  const card = await screen.findByRole("article", { name: /Dr P consultation/ });
  expect(within(card).getByText(/range or flag here may not belong together.*left out/)).toBeVisible();
  expect(within(card).queryByText(/read again/)).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: NAME })).not.toBeInTheDocument();
  await user.click(within(card).getByRole("button", { name: "Change a detail" }));
  const headline = await within(card).findByLabelText("The right words");
  await user.clear(headline);
  await user.type(headline, "consultation");
  expect(within(card).getByRole("button", { name: "Save change" })).toBeEnabled();
});
