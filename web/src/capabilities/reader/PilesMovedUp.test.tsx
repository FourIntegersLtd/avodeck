// Screen 9c, audit row FR-26: an entry a search moved up says so and names the search, before the page is read too (only
// the names of the searches, decision 0048), and the part they are in says that a search never moves an entry down.
import { screen, within } from "@testing-library/react";
import { expect, test } from "vitest";
import { axeViolations, renderAt } from "../../test/render";
import { mockOrder, orderEntry } from "./readingOrderMock";
import { CASE_ID } from "./testData";
import "./index";

const PATH = `/cases/${CASE_ID}/read/reading-order?group=match`;
const LEAD = "A search found something in each of these, so it moved them up. A search only ever moves an entry up. It never moves one down or takes one out.";
const row = (page: number) => screen.findByLabelText(`Entry on page ${page}`);

test("an entry a search moved up names the search, read or not", async () => {
  mockOrder([
    orderEntry(12, { routes: ["meaning", "rules"] }),
    orderEntry(13, { routes: ["codes"], read: true, locked: false, raises: [{ route: "codes", reason_key: "listed_code", label: null, mention: null, term_id: null, word_ids: [] }] }),
    orderEntry(14),
  ]);
  const { container } = renderAt(PATH);
  expect(within(await row(12)).getByText("Moved up by")).toBeVisible();
  expect(within(await row(12)).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["Search by meaning", "Search by set rules"]);
  expect(within(await row(13)).getByText("Moved up by")).toBeVisible();
  expect(within(await row(13)).getByText("Search for codes in the records: A code on the list for this issue")).toBeVisible();
  expect(within(await row(14)).queryByText("Moved up by")).toBeNull();
  expect(within(screen.getByRole("region", { name: "Found by a search" })).getByText(LEAD)).toBeVisible();
  expect(await axeViolations(container)).toEqual([]);
});

test("an entry to read in full is first for its own reason, so a search is only said to have found it as well", async () => {
  mockOrder([orderEntry(11, { core: true, core_reason: "period", routes: ["words"] })]);
  renderAt(PATH);
  expect(within(await row(11)).getByText("Also found by")).toBeVisible();
  expect(within(await row(11)).queryByText("Moved up by")).toBeNull();
  expect(screen.queryByText(LEAD)).toBeNull();
});
