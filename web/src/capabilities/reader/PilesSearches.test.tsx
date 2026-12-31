// Screen 9c: every search there is has a line, and one the server did not record for this order is said to be switched
// off, as the report's appendix says it (audit row FR-14).
import { screen, within } from "@testing-library/react";
import { expect, test } from "vitest";
import { http, json, server } from "../../test/api";
import { renderAt } from "../../test/render";
import { mockOrder, orderEntry } from "./readingOrderMock";
import { CASE_ID } from "./testData";
import "./index";

test("all five searches are listed in one order, those not recorded as switched off", async () => {
  mockOrder([orderEntry(11)]);
  const ran = { status: "ran", considered: 1, raised: 0, not_covered: 0 };
  server.use(http.get(`/v1/cases/${CASE_ID}/focus/searches`, () => json({ focus_version: 1, searches: [{ route: "rules", ...ran }, { route: "words", ...ran }, { route: "meaning", ...ran }] })));
  renderAt(`/cases/${CASE_ID}/read/reading-order`);
  const list = await screen.findByRole("list", { name: "How the searches went" });
  expect(within(list).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
    "Search for your words: This search ran",
    "Search for codes in the records: This search is switched off",
    "Search by meaning: This search ran",
    "Search by set rules: This search ran",
    "Suggested for reading: This search is switched off",
  ]);
});
