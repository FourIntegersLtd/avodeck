// Screen 09, N-032: "We weren't sure of these words" shows which words, on the card and on the page.
import { screen, within } from "@testing-library/react";
import type { Schemas } from "../../foundation/platform-client";
import { beforeEach, expect, test, vi } from "vitest";
import { forgetPages } from "../../foundation/lib/pageImageCache";
import { launchPack } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { CASE_ID, fact } from "./testData";
import { mockReader } from "./testing";
import "./index";

beforeEach(() => {
  forgetPages();
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:page"), revokeObjectURL: vi.fn() }));
});

const shaky = { ...fact(1), unsure_words: true, unsure_word_ids: ["p118w2b"] } as Schemas["FactOut"];

test("the doubtful word is marked on the card and boxed on the page", async () => {
  mockReader(launchPack, { alreadyRead: true, facts: [shaky] });
  renderAt(`/cases/${CASE_ID}/read/118`);
  const card = await screen.findByRole("article", { name: /Dr P consultation/ });
  const marked = await within(card).findByText("HC", { selector: "mark" });
  expect(marked).toBeVisible();
  expect(within(card).queryByText("Anusol", { selector: "mark" })).not.toBeInTheDocument();
  expect(await screen.findByTestId("unsure-p118w2b")).toHaveStyle({ left: "16%", top: "40%" });
});

test("nothing is marked before the page is read", async () => {
  const api = mockReader(launchPack, { facts: [shaky] });
  renderAt(`/cases/${CASE_ID}/read/118`);
  await screen.findByRole("button", { name: "I've read this page" });
  expect(screen.queryByTestId("unsure-p118w2b")).not.toBeInTheDocument();
  expect(api.wordRequests).toBe(0);
});
