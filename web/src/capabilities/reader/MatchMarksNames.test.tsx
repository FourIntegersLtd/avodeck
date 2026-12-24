// The words named beside a page are each named once, though the expert may have the same word under two issues (FR-22).
import { screen } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import { forgetPages } from "../../foundation/lib/pageImageCache";
import { launchPack } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { CASE_ID } from "./testData";
import { mockReader } from "./testing";
import "./index";

class FakeObserver {
  observe() {}
  disconnect() {}
  unobserve() {}
  takeRecords() {
    return [];
  }
}
beforeEach(() => {
  forgetPages();
  vi.stubGlobal("IntersectionObserver", FakeObserver);
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:page"), revokeObjectURL: vi.fn() }));
  Element.prototype.scrollIntoView = vi.fn();
});

test("a word kept under two issues is named once, and another word is still named", async () => {
  const id = (n: number) => `${n}1111111-1111-4111-8111-111111111111`;
  const terms = [{ id: id(1), term: "weight loss" }, { id: id(2), term: "Weight loss" }, { id: id(3), term: "tiredness" }];
  mockReader(launchPack, { alreadyRead: true, flags: { focus_filter: true }, terms });
  renderAt(`/cases/${CASE_ID}/read/118?match=p118w1a&term_id=${id(1)},${id(2)},${id(3)}`);
  expect(await screen.findByText("Marked on this page: words that match \"weight loss, tiredness\"")).toBeVisible();
});
