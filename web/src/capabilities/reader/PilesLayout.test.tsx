// Screen 9c, its layout: the next thing to do comes first, the groups are a list beside the open one, how the searches
// went folds away unless something needs seeing, and each entry says its pages and whether it was read.
import { screen, within } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";
import { http, json, server } from "../../test/api";
import { axeViolations, renderAt } from "../../test/render";
import { mockOrder, orderEntry } from "./readingOrderMock";
import { CASE_ID } from "./testData";
import "./index";

const C = `/v1/cases/${CASE_ID}`;
const PATH = `/cases/${CASE_ID}/read/reading-order`;
const LEAD = "Nothing is hidden. Read the pages in \"To read\" first. Every other page is in \"Other pages\".";
const after = (a: Node, b: Node) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
const nav = () => screen.findByRole("navigation", { name: "Groups of entries" });
const row = (page: number) => screen.findByLabelText(`Entry on page ${page}`);

function searches(...statuses: string[]) {
  const routes = ["words", "codes", "meaning", "rules", "ai_read"];
  server.use(http.get(`${C}/focus/searches`, () => json({ focus_version: 1, searches: statuses.map((status, i) => ({ route: routes[i], status, considered: 1, raised: 0, not_covered: 0 })) })));
}
const ALL_RAN = ["ran", "ran", "ran", "ran", "ran"];
const disclosure = async () => (await screen.findByRole("heading", { name: "How the searches went" })).closest("details")!;

describe("The top of the reading order", () => {
  test("is the heading, then the way to the next entry, then one short sentence; the total comes under the groups", async () => {
    mockOrder([orderEntry(11)]);
    const { container } = renderAt(PATH);
    const start = await screen.findByRole("button", { name: "Open the first unread entry" });
    const heading = screen.getByRole("heading", { level: 1, name: "Your reading order" });
    const order = screen.getByRole("link", { name: "Show all in page order" });
    const lead = screen.getByText(LEAD);
    const groups = await nav();
    expect(after(heading, start)).toBe(true);
    expect(after(start, order)).toBe(true);
    expect(after(order, lead)).toBe(true);
    expect(after(lead, groups)).toBe(true);
    expect(after(groups, screen.getByText("1 entry in all."))).toBe(true);
    expect(await axeViolations(container)).toEqual([]);
  });
});

describe("The lists", () => {
  test("are a list of links with the open one marked", async () => {
    mockOrder([orderEntry(11, { list: "to_read", sort_order: 1 }), orderEntry(12)]);
    renderAt(`${PATH}?group=other`);
    await row(12);
    const groups = within(await nav());
    expect(groups.getAllByRole("listitem")).toHaveLength(groups.getAllByRole("link").length);
    expect(groups.getByRole("link", { name: /Other pages/ })).toHaveAttribute("aria-current", "page");
    expect(groups.getByRole("link", { name: /To read/ })).not.toHaveAttribute("aria-current");
  });
});

describe("How the searches went", () => {
  test("is folded away when every search ran, and comes after the groups", async () => {
    mockOrder([orderEntry(11)]);
    searches(...ALL_RAN);
    renderAt(PATH);
    const details = await disclosure();
    expect(details).not.toHaveAttribute("open");
    expect(after(await nav(), details)).toBe(true);
  });

  test.each(["partial", "failed", "not_finished"])("is open when a search is %s", async (status) => {
    mockOrder([orderEntry(11)]);
    searches("ran", "ran", status, "ran", "ran");
    renderAt(PATH);
    expect(await disclosure()).toHaveAttribute("open");
  });

  test.each(["partial", "failed", "idle"] as const)("is open while the order is %s", async (status) => {
    mockOrder([orderEntry(11)], { status });
    searches(...ALL_RAN);
    renderAt(PATH);
    expect(await disclosure()).toHaveAttribute("open");
  });
});

describe("On a narrow window and a wide one", () => {
  afterEach(() => vi.unstubAllGlobals());
  const window960 = (wide: boolean) =>
    vi.stubGlobal("matchMedia", (query: string) => ({ matches: wide && query === "(min-width: 960px)", media: query, addEventListener: () => {}, removeEventListener: () => {} }));

  test("below 960px the entries come straight after the groups, then the total and the searches", async () => {
    window960(false);
    mockOrder([orderEntry(11)]);
    searches(...ALL_RAN);
    renderAt(PATH);
    const entry = await row(11);
    const details = await disclosure();
    const total = screen.getByText("1 entry in all.");
    expect(after(await nav(), entry)).toBe(true);
    expect(after(entry, total)).toBe(true);
    expect(after(total, details)).toBe(true);
  });

  test("from 960px the total and the searches stay with the groups", async () => {
    window960(true);
    mockOrder([orderEntry(11)]);
    searches(...ALL_RAN);
    renderAt(PATH);
    const entry = await row(11);
    expect(after(screen.getByText("1 entry in all."), entry)).toBe(true);
    expect(after(await disclosure(), entry)).toBe(true);
  });
});

describe("The open list", () => {
  test("is named, with how many of its entries are read", async () => {
    mockOrder([orderEntry(11, { read: true }), orderEntry(12), orderEntry(13)]);
    renderAt(PATH);
    await row(11);
    expect(screen.getByRole("heading", { level: 2, name: "Other pages" })).toBeVisible();
    expect(screen.getByText("1 of 3 read")).toBeVisible();
  });

  test("writes a large total the way the list's own count is written", async () => {
    mockOrder(Array.from({ length: 1234 }, (_, i) => orderEntry(i + 1)));
    renderAt(PATH);
    await row(1);
    expect(screen.getByText("1,234 entries in this group")).toBeVisible();
  });

  test("says only the total while more entries are waiting", async () => {
    mockOrder(Array.from({ length: 501 }, (_, i) => orderEntry(i + 1)));
    renderAt(PATH);
    await row(1);
    expect(screen.getByText("501 entries in this group")).toBeVisible();
    expect(screen.getByRole("heading", { level: 2, name: "Other pages" }).parentElement).not.toHaveTextContent(/of \d+ read/);
  });
});

describe("An entry", () => {
  test("says which page it is on", async () => {
    mockOrder([orderEntry(11)]);
    renderAt(PATH);
    expect(within(await row(11)).getByText("page 11")).toBeVisible();
  });

  test("shows whether it was read, and the one main button stays the way to the next entry", async () => {
    mockOrder([orderEntry(11, { read: true }), orderEntry(12)]);
    renderAt(PATH);
    const read = await row(11);
    expect(read).toHaveClass("rd-pile-entry--read");
    expect(within(read).getByText("You've read this")).toBeVisible();
    expect(await row(12)).not.toHaveClass("rd-pile-entry--read");
    for (const page of [11, 12]) expect(screen.getByRole("link", { name: `Read page ${page}` })).toHaveClass("av-button--outline");
    expect(screen.getByRole("button", { name: "Open the first unread entry" })).not.toHaveClass("av-button--outline");
  });
});
