// Screen 09's page viewer, batch 2 (approved 2026-10-23): finding words in the bundle, two pages side by
// side, full screen, and the expert's own bookmarks and private notes. The server searches only the words
// read from the pages (never the suggestions); searching is not reading. Runs under both pack sets.
import { screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import type { Schemas } from "../../foundation/platform-client";
import { fixturePack, launchPack } from "../../test/fixtures";
import { axeViolations, renderAt } from "../../test/render";
import { forgetPages } from "../../foundation/lib/pageImageCache";
import { forgetView } from "./viewer";
import { forgetSearch } from "./search";
import { CASE_ID, pageWords } from "./testData";
import { mockReader, moreTools, openFind, openTab } from "./testing";
import "./index";
import { readFileSync } from "node:fs";

beforeEach(() => {
  forgetPages();
  forgetView();
  forgetSearch();
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:page"), revokeObjectURL: vi.fn() }));
});

const PATH = `/cases/${CASE_ID}/read/118`;
const HITS = {
  12: { hits: 3, boxes: [{ x0: 0.1, y0: 0.2, x1: 0.3, y1: 0.25 }] },
  118: { hits: 2, boxes: [{ x0: 0.1, y0: 0.1, x1: 0.2, y1: 0.12 }, { x0: 0.5, y0: 0.6, x1: 0.7, y1: 0.62 }] },
};

describe.each([
  { name: "launch packs", pack: launchPack },
  { name: "fixture packs", pack: fixturePack },
])("The page viewer's tools under the $name", ({ pack }: { pack: Schemas["CasePack"] }) => {
  describe("finding words in the bundle", () => {
    test("lists the pages with the words and marks them on the page, without reading it", async () => {
      const api = mockReader(pack, { searchHits: HITS });
      const { user } = renderAt(PATH);
      await screen.findByRole("img", { name: "Page 118" });
      await openFind(user);
      const find = screen.getByRole("search", { name: "Find words in the bundle" });
      await user.type(within(find).getByRole("searchbox", { name: "Find words in the bundle" }), "chest pain");
      expect(await within(find).findByText("Result 2 of 2")).toBeVisible();
      expect(api.searches).toEqual([{ q: "chest pain" }]);
      await user.click(within(find).getByRole("button", { name: "Show all" }));
      const results = screen.getByRole("list", { name: "Pages with these words" });
      expect(within(results).getAllByRole("link").map((a) => a.textContent)).toEqual(["Page 12 · 3 times", "Page 118 · 2 times"]);
      // The hits on this page are marked over the picture.
      const marks = screen.getAllByTestId(/^search-hit-/);
      expect(marks).toHaveLength(2);
      expect(marks[0]).toHaveStyle({ left: "10%", top: "10%", width: "10%" });
      // Searching is not reading: no suggestions asked for, the page is still to be marked as read.
      expect(api.factRequests).toBe(0);
      expect(api.reads).toEqual([]);
      expect(screen.getByRole("button", { name: "I've read this page" })).toBeVisible();
    });

    test("a page from the list opens with its hits marked; Clear search takes the marks away", async () => {
      mockReader(pack, { searchHits: HITS });
      const { user } = renderAt(PATH);
      await screen.findByRole("img", { name: "Page 118" });
      await openFind(user);
      await user.type(screen.getByRole("searchbox", { name: "Find words in the bundle" }), "chest pain");
      await user.click(await screen.findByRole("button", { name: "Show all" }));
      await user.click(await screen.findByRole("link", { name: "Page 12 · 3 times" }));
      expect(await screen.findByRole("img", { name: "Page 12" })).toBeVisible();
      expect(screen.getAllByTestId(/^search-hit-/)).toHaveLength(1);
      // The count stays for the visit, so the expert can go on to the next page with the words.
      expect(screen.getByText("Result 1 of 2")).toBeVisible();
      await user.click(screen.getByRole("button", { name: "Clear search" }));
      expect(screen.queryAllByTestId(/^search-hit-/)).toHaveLength(0);
      expect(screen.queryByRole("list", { name: "Pages with these words" })).not.toBeInTheDocument();
    });

    test("says so when nothing is found, and asks for at least two letters before asking the server", async () => {
      const api = mockReader(pack);
      const { user } = renderAt(PATH);
      await screen.findByRole("img", { name: "Page 118" });
      await openFind(user);
      const box = screen.getByRole("searchbox", { name: "Find words in the bundle" });
      await user.type(box, "a");
      expect(await screen.findByText("Type at least two letters or numbers.")).toBeVisible();
      expect(api.searches).toEqual([]);
      await user.type(box, "spirin");
      expect(await screen.findByText("We didn't find those words on any page.")).toBeVisible();
    });
  });

  describe("two pages side by side", () => {
    test("shows the next page beside this one; any page number can be chosen", async () => {
      mockReader(pack);
      const { user } = renderAt(PATH);
      await screen.findByRole("toolbar", { name: "Page view" });
      await screen.findByRole("img", { name: "Page 118" });
      const two = async () => within(await moreTools(user)).getByRole("menuitemcheckbox", { name: "Two pages side by side" });
      expect(await two()).toHaveAttribute("aria-checked", "false");
      await user.click(await two());
      expect(await two()).toHaveAttribute("aria-checked", "true");
      await user.keyboard("{Escape}");
      expect(await screen.findByRole("img", { name: "Page 119" })).toBeVisible();
      const beside = screen.getByRole("textbox", { name: "Page beside it" });
      await user.clear(beside);
      await user.type(beside, "40");
      await user.click(screen.getByRole("button", { name: "Show" }));
      expect(await screen.findByRole("img", { name: "Page 40" })).toBeVisible();
      expect(screen.getByRole("img", { name: "Page 118" })).toBeVisible();
      await user.click(await two());
      expect(screen.queryByRole("img", { name: "Page 40" })).not.toBeInTheDocument();
    });

    test("a page with a clearer copy shows the copy beside it", async () => {
      mockReader(pack, { clearer: { page: 1201, read: false, words: pageWords() } });
      const { user } = renderAt(PATH);
      await screen.findByRole("toolbar", { name: "Page view" });
      await screen.findByRole("img", { name: "Page 118" });
      await user.click(within(await moreTools(user)).getByRole("menuitemcheckbox", { name: "Two pages side by side" }));
      expect(await screen.findByRole("img", { name: "Page 1201" })).toBeVisible();
    });
  });

  describe("full screen", () => {
    test("the Full screen button and F fill the window; Escape comes back", async () => {
      mockReader(pack);
      const { user, container } = renderAt(PATH);
      await screen.findByRole("toolbar", { name: "Page view" });
      await screen.findByRole("img", { name: "Page 118" });
      const bar = screen.getByRole("toolbar", { name: "Page view" });
      await user.click(within(bar).getByRole("button", { name: "Full screen" }));
      expect(container.querySelector(".rd")).toHaveClass("rd--full");
      // The bar stays, and the same button now leaves full screen.
      expect(within(bar).getByRole("button", { name: "Leave full screen" })).toHaveAttribute("aria-pressed", "true");
      await user.click(within(bar).getByRole("button", { name: "Leave full screen" }));
      expect(container.querySelector(".rd")).not.toHaveClass("rd--full");
      expect(within(bar).getByRole("button", { name: "Full screen" })).toHaveAttribute("aria-pressed", "false");
      await user.click(within(bar).getByRole("button", { name: "Full screen" }));
      await user.keyboard("{Escape}");
      expect(container.querySelector(".rd")).not.toHaveClass("rd--full");
      await user.keyboard("f");
      expect(container.querySelector(".rd")).toHaveClass("rd--full");
      await user.keyboard("f");
      expect(container.querySelector(".rd")).not.toHaveClass("rd--full");
      // Not while typing.
      await user.type(screen.getByRole("textbox", { name: "Go to page" }), "f");
      expect(container.querySelector(".rd")).not.toHaveClass("rd--full");
    });

    test("full screen keeps what we found beside the page", () => {
      const readerCss = readFileSync("src/capabilities/reader/reader.css", "utf8");
      expect(readerCss).toContain(".rd--full");
      const rules = readerCss.split("}").filter((r) => r.includes(".rd--full"));
      expect(rules.some((r) => /\.rd-side|\.rd-split/.test(r) && /display:\s*none/.test(r))).toBe(false);
      expect(rules.some((r) => r.includes(".rd-pane") && r.includes("100%"))).toBe(false);
    });
  });

  describe("your bookmarks and private notes", () => {
    test("bookmarking a page and keeping a note saves them for you only, without reading the page", async () => {
      const api = mockReader(pack);
      const { user } = renderAt(PATH);
      await screen.findByRole("img", { name: "Page 118" });
      const mark = await screen.findByRole("checkbox", { name: "Bookmark this page" });
      expect(mark).not.toBeChecked();
      await user.click(mark);
      await waitFor(() => expect(mark).toBeChecked());
      await openTab(user, "My notes");
      await user.click(screen.getByRole("button", { name: "Add a note" }));
      expect(screen.getByText("Only you see your bookmarks and notes. They are not part of the records.")).toBeVisible();
      await user.type(screen.getByRole("textbox", { name: "Your note on this page" }), "Ask about the missing letter");
      await user.click(screen.getByRole("button", { name: "Save note" }));
      expect(await screen.findByText("Note saved.")).toBeVisible();
      expect(api.noteSaves).toEqual([
        { page: 118, body: { bookmarked: true, note: "" } },
        { page: 118, body: { bookmarked: true, note: "Ask about the missing letter" } },
      ]);
      expect(api.reads).toEqual([]);
      expect(api.factRequests).toBe(0);
    });

    test("your bookmarks list opens each page, and a page shows its note when opened", async () => {
      mockReader(pack, { notes: [{ page_no: 12, bookmarked: true, note: "" }, { page_no: 118, bookmarked: false, note: "Check the dose" }] });
      const { user } = renderAt(PATH);
      await screen.findByRole("img", { name: "Page 118" });
      await openTab(user, "My notes");
      await user.click(await screen.findByRole("button", { name: "Your note on this page" }));
      expect(await screen.findByRole("textbox", { name: "Your note on this page" })).toHaveValue("Check the dose");
      await user.click(screen.getByRole("button", { name: "All your notes (2)" }));
      const list = screen.getByRole("list", { name: "Your bookmarks and notes" });
      await user.click(within(list).getByRole("link", { name: /Page 12/ }));
      expect(await screen.findByRole("img", { name: "Page 12" })).toBeVisible();
      expect(screen.getByRole("checkbox", { name: "Bookmark this page" })).toBeChecked();
      await openTab(user, "My notes");
      await user.click(screen.getByRole("button", { name: "Add a note" }));
      expect(screen.getByRole("textbox", { name: "Your note on this page" })).toHaveValue("");
    });

    test("every tool open passes axe", async () => {
      mockReader(pack, { searchHits: HITS, notes: [{ page_no: 12, bookmarked: true, note: "" }] });
      const { user, container } = renderAt(PATH);
      await screen.findByRole("toolbar", { name: "Page view" });
      await screen.findByRole("img", { name: "Page 118" });
      await openFind(user);
      await user.type(screen.getByRole("searchbox", { name: "Find words in the bundle" }), "chest");
      await screen.findByText("Result 2 of 2");
      await user.click(within(await moreTools(user)).getByRole("menuitemcheckbox", { name: "Two pages side by side" }));
      await screen.findByRole("img", { name: "Page 119" });
      await openTab(user, "My notes");
      await user.click(await screen.findByRole("button", { name: "Add a note" }));
      await user.click(await screen.findByRole("button", { name: "All your notes (1)" }));
      expect(await axeViolations(container)).toEqual([]);
    });
  });
});
