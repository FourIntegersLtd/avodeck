// Wherever a date the software was not sure of is printed, the screen says to check it on the page.
import { screen, within } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import { forgetPages } from "../../foundation/lib/pageImageCache";
import { launchPack } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { CASE_ID, fact } from "./testData";
import { mockReader } from "./testing";
import "./index";

const CHECK = "Please check this date on the page";

beforeEach(() => {
  forgetPages();
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:page"), revokeObjectURL: vi.fn() }));
});

test("a suggestion's row says so; a checked one and a sure one do not", async () => {
  mockReader(launchPack, {
    alreadyRead: true,
    facts: [fact(1), fact(2, { date_basis: "please_check" }), fact(3, { date_basis: "please_check", status: "verified" })],
  });
  renderAt(`/cases/${CASE_ID}/read/118`);
  const list = await screen.findByRole("list", { name: "What we found on this page" });
  const rows = within(list).getAllByRole("button", { expanded: false });
  expect(within(list).getAllByText(CHECK)).toHaveLength(1);
  expect(rows.some((row) => row.textContent?.includes(CHECK))).toBe(true);
});

test("another record of the day says so in the open card", async () => {
  const related = [{ fact_id: fact(2).id, kind: "consultation", value: "cough", event_date: "2024-05-15", status: "suggested", date_to_check: true }];
  mockReader(launchPack, { alreadyRead: true, facts: [fact(1, { related })] });
  renderAt(`/cases/${CASE_ID}/read/118`);
  const card = await screen.findByRole("article", { name: /.+/ });
  expect(within(card).getByText(CHECK, { exact: false })).toBeVisible();
});
