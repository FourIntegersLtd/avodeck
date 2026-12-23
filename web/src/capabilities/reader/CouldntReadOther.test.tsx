// Screen 10, N-011: pages that were hard to read, or gave no facts, are not "no pages we couldn't read".
import { screen, within } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import { apiError, http, server } from "../../test/api";
import { forgetPages } from "../../foundation/lib/pageImageCache";
import { launchPack } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { CASE_ID } from "./testData";
import { mockReader } from "./testing";
import "./index";

beforeEach(() => {
  forgetPages();
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:page"), revokeObjectURL: vi.fn() }));
});

const PATH = `/cases/${CASE_ID}/read/couldnt-read`;
const NONE = "There were no pages we couldn't read.";
const links = (name: string) =>
  within(screen.getByRole("region", { name }))
    .getAllByRole("link")
    .map((a) => [a.textContent, a.getAttribute("href")]);
const to = (n: number) => [`Page ${n}`, `/cases/${CASE_ID}/read/${n}`];

test("pages that were hard to read, and pages with no facts, are listed with a link to each", async () => {
  mockReader(launchPack, { queue: [], hardPages: [23, 28], noFacts: { failed: [4], empty: [7, 28] } });
  renderAt(PATH);
  await screen.findByRole("region", { name: "Pages with no facts listed" });
  expect(links("Pages that were hard to read")).toEqual([to(23), to(28)]);
  expect(links("Pages with no facts listed")).toEqual([to(4), to(7), to(28)]);
  expect(screen.getByText("We couldn't read these properly:")).toBeVisible();
  expect(screen.getByText("We found nothing to list on these:")).toBeVisible();
  expect(screen.queryByText(NONE)).not.toBeInTheDocument();
});

test("a page already waiting to be typed out is not listed a second time", async () => {
  mockReader(launchPack, { noFacts: { failed: [612] } });
  renderAt(PATH);
  await screen.findByRole("button", { name: "Save and next page" });
  expect(screen.queryByRole("region", { name: "Pages with no facts listed" })).not.toBeInTheDocument();
});

test("if the other lists cannot be loaded, the screen does not claim there were none", async () => {
  mockReader(launchPack, { queue: [] });
  server.use(http.get(`/v1/cases/${CASE_ID}/bundle/summary`, () => apiError(500, "internal")));
  renderAt(PATH);
  expect(await screen.findByText("We couldn't load the pages with no facts. Please try again.")).toBeVisible();
  expect(screen.queryByText(NONE)).not.toBeInTheDocument();
});
