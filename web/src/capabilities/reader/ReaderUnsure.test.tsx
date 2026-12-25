// U-067, reader half: a fact whose words the computer was not sure of says so; the couldn't-read screen is
// honest when empty, keeps its message beside the box, and says what "Ask for another reading" does.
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

const SHAKY = "We weren't sure of these words. Check them against the page.";
const shaky = (over: Partial<Schemas["FactOut"]>) => ({ ...fact(1, over), unsure_words: true }) as Schemas["FactOut"];

test("a suggestion on words the computer was not sure of says so", async () => {
  mockReader(launchPack, { alreadyRead: true, facts: [shaky({})] });
  renderAt(`/cases/${CASE_ID}/read/118`);
  const card = await screen.findByRole("article", { name: /Dr P consultation/ });
  expect(within(card).getByText(SHAKY)).toBeVisible();
});

test("once the expert has checked it, the warning goes", async () => {
  mockReader(launchPack, { alreadyRead: true, facts: [shaky({ status: "verified" })] });
  renderAt(`/cases/${CASE_ID}/read/118`);
  await screen.findByRole("article", { name: /Dr P consultation/ });
  expect(screen.queryByText(SHAKY)).not.toBeInTheDocument();
});

test("once checked, the card still says the words were hard to read; one marked not right does not", async () => {
  mockReader(launchPack, { alreadyRead: true, facts: [shaky({ status: "verified" })] });
  const { unmount } = renderAt(`/cases/${CASE_ID}/read/118`);
  const card = await screen.findByRole("article", { name: /Dr P consultation/ });
  expect(within(card).getByText(/hard to read. You have checked them/)).toBeVisible();
  unmount();
  mockReader(launchPack, { alreadyRead: true, facts: [shaky({ status: "rejected" })] });
  renderAt(`/cases/${CASE_ID}/read/118`);
  await screen.findByRole("button", { name: /Dr P consultation/ });
  expect(screen.queryByText(/hard to read/)).not.toBeInTheDocument();
});

test("a date we were not sure of says so on the card", async () => {
  mockReader(launchPack, { alreadyRead: true, facts: [fact(1, { event_date: null, date_basis: "please_check" }), fact(2, { date_basis: "printed" })] });
  const { user } = renderAt(`/cases/${CASE_ID}/read/118`);
  const card = await screen.findByRole("article", { name: /Dr P consultation/ });
  expect(within(card).getByText("We weren't sure of this date. Please check it on the page.")).toBeVisible();
  await user.click(screen.getByRole("button", { name: /Anusol HC/ }));
  await screen.findByRole("article", { name: /Anusol/ });
  expect(screen.queryByText(/weren't sure of this date/)).not.toBeInTheDocument();
});

test("once the expert has checked a fact, the note about its date goes", async () => {
  mockReader(launchPack, { alreadyRead: true, facts: [fact(1, { status: "verified", date_basis: "please_check" })] });
  renderAt(`/cases/${CASE_ID}/read/118`);
  const card = await screen.findByRole("article", { name: /Dr P consultation/ });
  expect(within(card).queryByText(/weren't sure of this date/)).not.toBeInTheDocument();
});

test("with no page we couldn't read, the screen says so and counts nothing", async () => {
  mockReader(launchPack, { queue: [] });
  renderAt(`/cases/${CASE_ID}/read/couldnt-read`);
  expect(await screen.findByText("There were no pages we couldn't read.")).toBeVisible();
  expect(screen.queryByText("0 of 0 done")).not.toBeInTheDocument();
  expect(screen.queryByText("All done. Thank you.")).not.toBeInTheDocument();
});

test("the message is beside the box, and another reading says what it does", async () => {
  mockReader(launchPack);
  const { user } = renderAt(`/cases/${CASE_ID}/read/couldnt-read`);
  await user.click(await screen.findByRole("button", { name: "Save and next page" }));
  const message = await screen.findByText("Type what the page says first.");
  expect(message.closest(".rd-form")).not.toBeNull();
  expect(screen.getByText("The computer reads the picture again and shows its words here for you to check. Nothing is saved until you save it.")).toBeVisible();
  expect(screen.getByRole("navigation", { name: "Pages we couldn't read", hidden: true })).toBeInTheDocument();
});
