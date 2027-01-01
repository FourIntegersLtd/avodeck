// The words named beside a page are each named once, though the expert may have the same word under two issues (FR-22).
import { screen } from "@testing-library/react";
import { beforeEach, expect, test } from "vitest";
import { launchPack } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { CASE_ID } from "./testData";
import { mockReader, stubPagePictures } from "./testing";
import "./index";

beforeEach(stubPagePictures);

test("a word kept under two issues is named once, and another word is still named", async () => {
  const id = (n: number) => `${n}1111111-1111-4111-8111-111111111111`;
  const matched = ["weight loss", "Weight loss", "tiredness"].map((term, i) => ({ term_id: id(i + 1), term, page_no: 118, word_ids: ["p118w1a"] }));
  const entry = "00000000-0000-4000-8000-000000000001";
  mockReader(launchPack, { alreadyRead: true, flags: { focus_filter: true }, entries: [{ id: entry, first_page: 118, read: true, matched }] });
  renderAt(`/cases/${CASE_ID}/read/118?entry=${entry}&match=p118w1a&term_id=${id(1)},${id(2)},${id(3)}`);
  expect(await screen.findByText("Marked on this page: words that match \"weight loss, tiredness\"")).toBeVisible();
});
