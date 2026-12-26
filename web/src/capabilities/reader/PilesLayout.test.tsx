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
const LEAD = "Nothing is hidden. The entries to read in full are in the first group, and at the top of each other group.";
const after = (a: Node, b: Node) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
const nav = () => screen.findByRole("navigation", { name: "Groups of entries" });
const row = (page: number) => screen.findByLabelText(`Entry on page ${page}`);

type Moved = Partial<Record<"earlier" | "later" | "core_joined" | "core_left" | "added", number>>;
function searches(...statuses: string[]) {
  movedSearches(undefined, ...statuses);
}
function movedSearches(moved: Moved | undefined, ...statuses: string[]) {
  const routes = ["words", "codes", "meaning", "rules", "ai_read"];
  server.use(
    http.get(`${C}/focus/searches`, () =>
      json({ focus_version: 1, ...(moved ? { moved: { earlier: 0, later: 0, ...moved } } : {}), searches: statuses.map((status, i) => ({ route: routes[i], status, considered: 1, raised: 0, not_covered: 0 })) }),
    ),
  );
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

describe("The groups", () => {
  test("are a list of links with the open one marked", async () => {
    mockOrder([orderEntry(11), orderEntry(12, { band: "possible" })]);
    renderAt(`${PATH}?group=possible`);
    await row(12);
    const groups = within(await nav());
    expect(groups.getAllByRole("listitem")).toHaveLength(groups.getAllByRole("link").length);
    expect(groups.getByRole("link", { name: /Read next/ })).toHaveAttribute("aria-current", "page");
    expect(groups.getByRole("link", { name: /Read first/ })).not.toHaveAttribute("aria-current");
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

describe("Changes since the last sort", () => {
  test.each<[string, Moved]>([
    ["moved to another group", { earlier: 1 }],
    ["added to the ones to read in full", { core_joined: 1 }],
    ["taken off the ones to read in full", { core_left: 2 }],
    ["new to the sort", { added: 1 }],
  ])("are not folded away: entries %s", async (_, moved) => {
    mockOrder([orderEntry(11)]);
    movedSearches(moved, ...ALL_RAN);
    renderAt(PATH);
    expect(await disclosure()).toHaveAttribute("open");
  });

  test("with nothing changed, how the searches went stays folded away", async () => {
    mockOrder([orderEntry(11)]);
    movedSearches({}, ...ALL_RAN);
    renderAt(PATH);
    const details = await disclosure();
    expect(details).not.toHaveAttribute("open");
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

describe("The open group", () => {
  test("is named, with how many of its entries are read", async () => {
    mockOrder([orderEntry(11, { read: true, locked: false }), orderEntry(12), orderEntry(13)]);
    renderAt(PATH);
    await row(11);
    expect(screen.getByRole("heading", { level: 2, name: "Read first" })).toBeVisible();
    expect(screen.getByText("1 of 3 read")).toBeVisible();
  });

  test("writes a large total the way the group's own count is written", async () => {
    mockOrder(Array.from({ length: 1234 }, (_, i) => orderEntry(i + 1)));
    renderAt(PATH);
    await row(1);
    expect(screen.getByText("1,234 entries in this group")).toBeVisible();
  });

  test("says how much of what must be read in full is read once, not on its tab as well", async () => {
    mockOrder([orderEntry(11, { core: true, core_reason: "kind", read: true, locked: false }), orderEntry(12, { core: true, core_reason: "kind" })]);
    renderAt(PATH);
    await row(11);
    expect(screen.getAllByText("1 of 2 read")).toHaveLength(1);
    expect(screen.getByRole("heading", { level: 2, name: "Must read in full" }).parentElement).toHaveTextContent("1 of 2 read");
  });

  test("says only the total while more entries are waiting", async () => {
    mockOrder(Array.from({ length: 501 }, (_, i) => orderEntry(i + 1)));
    renderAt(PATH);
    await row(1);
    expect(screen.getByText("501 entries in this group")).toBeVisible();
    expect(screen.getByRole("heading", { level: 2, name: "Read first" }).parentElement).not.toHaveTextContent(/of \d+ read/);
  });
});

describe("An entry", () => {
  test("says which pages it is on", async () => {
    mockOrder([orderEntry(11), orderEntry(20, { last_page: 21 })]);
    renderAt(PATH);
    expect(within(await row(11)).getByText("page 11")).toBeVisible();
    expect(within(await row(20)).getByText("pages 20 to 21")).toBeVisible();
  });

  test("shows whether it was read, and only the first unread one has the main button", async () => {
    mockOrder([orderEntry(11, { read: true, locked: false }), orderEntry(12), orderEntry(13)]);
    renderAt(PATH);
    const read = await row(11);
    expect(read).toHaveClass("rd-pile-entry--read");
    expect(within(read).getByText("You've read this")).toBeVisible();
    expect(await row(12)).not.toHaveClass("rd-pile-entry--read");
    const button = (page: number) => screen.getByRole("link", { name: `Read page ${page}` });
    expect(button(11)).toHaveClass("av-button--outline");
    expect(button(12)).not.toHaveClass("av-button--outline");
    expect(button(13)).toHaveClass("av-button--outline");
  });
});
