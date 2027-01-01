// Screen 9c, the two lists (seventh review C.1): "To read" and "Other pages". Before a page is read an entry shows only
// where it is and its sort order; after the read it says what it is and why it was to be read.
import { screen, within } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import type { Schemas } from "../../foundation/platform-client";
import { axeViolations, renderAt } from "../../test/render";
import { mockOrder, orderEntry } from "./readingOrderMock";
import { CASE_ID } from "./testData";
import "./index";

const PATH = `/cases/${CASE_ID}/read/reading-order`;
const row = (page: number) => screen.findByLabelText(`Entry on page ${page}`);
const owed = (origin: "core" | "processing_exception" | "ai_positive", label_key: string, label: string | null = null) => ({ origin, label_key, label });
const readEntry = (page: number, over: Partial<Schemas["PileEntry"]> = {}) =>
  orderEntry(page, { read: true, kind: "consultation", event_date: "2021-03-03", date_basis: null, matched: [], raises: [], obligations: [], issues: [], grades: [], processing_state: null, ...over });

test("'To read' opens first when there is any, with how many are in each list", async () => {
  mockOrder([orderEntry(11, { list: "to_read", sort_order: 1 }), orderEntry(12), orderEntry(13)]);
  const { container } = renderAt(PATH);
  expect(await row(11)).toBeVisible();
  expect(screen.queryByLabelText("Entry on page 12")).toBeNull();
  const lists = within(screen.getByRole("navigation", { name: "Groups of entries" }));
  expect(lists.getByRole("link", { name: /To read/ })).toHaveAttribute("aria-current", "page");
  expect(lists.getByRole("link", { name: /To read/ })).toHaveTextContent("1");
  expect(lists.getByRole("link", { name: /Other pages/ })).toHaveTextContent("2");
  expect(await axeViolations(container)).toEqual([]);
});

test("with nothing to read the other pages open, in the server's order with their sort order", async () => {
  mockOrder([orderEntry(30, { sort_order: 2 }), orderEntry(12)]);
  renderAt(PATH);
  expect(await row(30)).toBeVisible();
  expect(screen.getByRole("heading", { level: 2, name: "Other pages" })).toBeVisible();
  expect(screen.getAllByRole("article").map((a) => a.getAttribute("aria-label"))).toEqual(["Entry on page 30", "Entry on page 12"]);
  expect(within(await row(30)).getByText("Sort order 2")).toBeVisible();
});

test("an entry not read yet shows only where it is: no kind, date or reason", async () => {
  mockOrder([orderEntry(11, { list: "to_read", sort_order: 1 })]);
  renderAt(PATH);
  const one = await row(11);
  expect(within(one).getByText("page 11")).toBeVisible();
  expect(within(one).getByText("Page 11 of its document")).toBeVisible();
  expect(within(one).getByText("Not read yet")).toBeVisible();
  expect(within(one).queryByRole("list", { name: "Why this is here" })).toBeNull();
  expect(within(one).queryByText(/Consultation|2021/)).toBeNull();
  expect(within(one).queryByText(/Sort order/)).toBeNull(); // every page to read is the same
});

test("a read entry says what it is and, in plain words, why it was to be read", async () => {
  mockOrder([
    readEntry(11, { obligations: [owed("core", "undated"), owed("processing_exception", "ocr_failed"), owed("ai_positive", "zz_key", "zz pack words"), owed("ai_positive", "zz_unnamed")] }),
  ]);
  renderAt(PATH);
  const one = await row(11);
  expect(within(one).getByText("Consultation")).toBeVisible();
  const why = within(one).getByRole("list", { name: "Why this is here" });
  expect(within(why).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["It has no date", "We couldn't read this page", "zz pack words", "Found by the extra check"]);
  expect(one).not.toHaveTextContent(/zz_key|zz_unnamed/);
});

test("'To read' says how many are in it: a page read leaves it, so no share of it is ever read", async () => {
  mockOrder([orderEntry(11, { list: "to_read", sort_order: 1 }), orderEntry(12, { list: "to_read", sort_order: 1 })]);
  renderAt(PATH);
  await row(11);
  expect(screen.getByText("2 entries in this group")).toBeVisible();
  expect(screen.queryByText(/of 2 read/)).toBeNull();
});

test("a page whose earlier read did not count says to read it again, never that it is done", async () => {
  mockOrder([readEntry(11, { list: "to_read", sort_order: 1, read_again: true })]);
  renderAt(PATH);
  const one = await row(11);
  expect(within(one).getByText("Please read this page again")).toBeVisible();
  expect(within(one).queryByText("You've read this")).toBeNull();
});

describe("While the pages are being checked", () => {
  test("it says more may be added", async () => {
    mockOrder([orderEntry(11)], { checking: true });
    renderAt(PATH);
    expect(await screen.findByText(/We're still checking the pages/)).toBeVisible();
  });

  test("and says nothing when the check is done", async () => {
    mockOrder([orderEntry(11)]);
    renderAt(PATH);
    await row(11);
    expect(screen.queryByText(/We're still checking/)).toBeNull();
  });
});

test("an empty list says so", async () => {
  mockOrder([orderEntry(11)]);
  renderAt(`${PATH}?group=to_read`);
  expect(await screen.findByText("Nothing in this group.")).toBeVisible();
});
