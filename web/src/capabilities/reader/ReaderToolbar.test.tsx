// Screen 09's page toolbar (approved 2026-10-24): one calm row with the tools used most (Turn page, zoom,
// Find words, More tools); the rest sit under "More tools", grouped. Finding words shows its results in a
// clear strip, opens the first page with the words and steps through them. Runs under both pack sets.
import { screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import type { Schemas } from "../../foundation/platform-client";
import { fixturePack, launchPack } from "../../test/fixtures";
import { http, json, server } from "../../test/api";
import { axeViolations, renderAt } from "../../test/render";
import { forgetPages } from "../../foundation/lib/pageImageCache";
import { forgetSearch } from "./search";
import { forgetView } from "./viewer";
import { CASE_ID, EXPERT_ACTIONS, theCase } from "./testData";
import { mockReader, moreTools } from "./testing";
import "./index";

beforeEach(() => {
  forgetPages();
  forgetView();
  forgetSearch();
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:page"), revokeObjectURL: vi.fn() }));
});

const PATH = `/cases/${CASE_ID}/read/118`;
const box = { x0: 0.1, y0: 0.2, x1: 0.3, y1: 0.25 };
const ELSEWHERE = { 12: { hits: 3, boxes: [box] }, 40: { hits: 1, boxes: [box] }, 41: { hits: 2, boxes: [box] } };

describe.each([
  { name: "launch packs", pack: launchPack },
  { name: "fixture packs", pack: fixturePack },
])("The page toolbar under the $name", ({ pack }: { pack: Schemas["CasePack"] }) => {
  test("shows only the page capsule, zoom, Find, More and Full screen; the rest wait under More tools", async () => {
    mockReader(pack);
    const { user } = renderAt(PATH);
    const bar = await screen.findByRole("toolbar", { name: "Page view" });
    expect(within(bar).getAllByRole("button").map((b) => b.getAttribute("aria-label") ?? b.textContent)).toEqual([
      "Page before",
      "Page after",
      "Zoom out",
      "Zoom in",
      "Find",
      "More",
      "Full screen",
    ]);
    for (const name of ["Turn page", "Clip", "Two pages side by side", "Fit to width", "Whole page", "Make it clearer…", "Clearer copy", "Turn left", "Upside down", "Undo turn"]) {
      expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
    }
    expect(screen.queryByRole("link", { name: "This is not this patient's page…" })).not.toBeInTheDocument();
    expect(screen.queryByRole("searchbox", { name: "Find words in the bundle" })).not.toBeInTheDocument();

    const more = within(bar).getByRole("button", { name: "More" });
    expect(more).toHaveAttribute("aria-expanded", "false");
    await user.click(more);
    expect(more).toHaveAttribute("aria-expanded", "true");
    const panel = screen.getByRole("menu", { name: "More" });
    expect(within(panel).getByRole("group", { name: "Turning" })).toBeVisible();
    for (const name of ["Turn page", "Clip", "Turn left", "Upside down", "Undo turn", "Fit to width", "Whole page", "Make it clearer…", "Two pages side by side", "Clearer copy"]) {
      expect(within(panel).getByRole(["Fit to width", "Whole page", "Two pages side by side", "Clip"].includes(name) ? "menuitemcheckbox" : "menuitem", { name })).toBeVisible();
    }
    expect(within(panel).getByRole("menuitem", { name: "This is not this patient's page…" })).toBeVisible();
    expect(within(panel).queryByRole("button", { name: "Full screen" })).not.toBeInTheDocument();
    // Go to page stays on show, beside the source.
    expect(screen.getByRole("textbox", { name: "Go to page" })).toBeVisible();
  });

  test("Turn page turns the page a quarter clockwise at once and saves it", async () => {
    const api = mockReader(pack);
    const { user } = renderAt(PATH);
    await screen.findByRole("toolbar", { name: "Page view" });
    await screen.findByRole("img", { name: "Page 118" });
    await user.click(within(await moreTools(user)).getByRole("menuitem", { name: "Turn page" }));
    expect(screen.getByTestId("page-turn")).toHaveAttribute("data-turn", "90");
    await waitFor(() => expect(api.turns).toEqual([{ page: 118, body: { degrees: 90 } }]));
  });

  test("More tools closes on Escape and once a tool is picked", async () => {
    mockReader(pack);
    const { user } = renderAt(PATH);
    const bar = await screen.findByRole("toolbar", { name: "Page view" });
    const more = within(bar).getByRole("button", { name: "More" });
    await user.click(more);
    expect(screen.getByRole("menu", { name: "More" })).toBeVisible();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("menu", { name: "More" })).not.toBeInTheDocument();
    expect(more).toHaveAttribute("aria-expanded", "false");
    expect(more).toHaveFocus();

    await user.click(more);
    await user.click(within(screen.getByRole("menu", { name: "More" })).getByRole("menuitemcheckbox", { name: "Two pages side by side" }));
    expect(screen.queryByRole("menu", { name: "More" })).not.toBeInTheDocument();
    expect(await screen.findByRole("img", { name: "Page 119" })).toBeVisible();
  });

  test("someone who may not turn pages sees no turn controls, on the bar or under More tools", async () => {
    mockReader(pack);
    server.use(http.get(`/v1/cases/${CASE_ID}`, () => json(theCase({ allowed_actions: EXPERT_ACTIONS.filter((a) => a !== "page.rotate") }))));
    const { user } = renderAt(PATH);
    const bar = await screen.findByRole("toolbar", { name: "Page view" });
    await user.click(within(bar).getByRole("button", { name: "More" }));
    const panel = screen.getByRole("menu", { name: "More" });
    expect(within(panel).queryByRole("group", { name: "Turning" })).not.toBeInTheDocument();
    expect(within(panel).queryByRole("menuitem", { name: "Turn page" })).not.toBeInTheDocument();
    expect(within(panel).queryByRole("menuitem", { name: "Turn left" })).not.toBeInTheDocument();
    expect(within(panel).getByRole("menuitemcheckbox", { name: "Fit to width" })).toBeVisible();
  });

  describe("finding words", () => {
    async function search(user: ReturnType<typeof renderAt>["user"], q: string) {
      const bar = await screen.findByRole("toolbar", { name: "Page view" });
      await user.click(within(bar).getByRole("button", { name: "Find" }));
      const input = screen.getByRole("searchbox", { name: "Find words in the bundle" });
      expect(input).toHaveFocus();
      await user.type(input, q);
    }

    test("opens the first page with the words, and Next and Previous step through the pages found", async () => {
      mockReader(pack, { searchHits: ELSEWHERE });
      const { user } = renderAt(PATH);
      await screen.findByRole("img", { name: "Page 118" });
      await search(user, "chest pain");
      // Its own picture, not the empty frame that comes first under the same name.
      await waitFor(() => expect(screen.getByRole("img", { name: "Page 12" }).tagName).toBe("IMG"));
      const strip = screen.getByRole("search", { name: "Find words in the bundle" });
      expect(within(strip).getByText("Result 1 of 3")).toBeVisible();
      await user.click(within(strip).getByRole("button", { name: "Show all" }));
      expect(within(screen.getByRole("list", { name: "Pages with these words" })).getByRole("link", { name: "Page 12 · 3 times" })).toHaveAttribute("aria-current", "page");
      expect(screen.getAllByTestId(/^search-hit-/)).toHaveLength(1);
      const previous = within(strip).getByRole("button", { name: "Previous page with the words" });
      expect(previous).toBeDisabled();
      await user.click(within(strip).getByRole("button", { name: "Next page with the words" }));
      expect(await screen.findByRole("img", { name: "Page 40" })).toBeVisible();
      await user.click(within(strip).getByRole("button", { name: "Next page with the words" }));
      expect(await screen.findByRole("img", { name: "Page 41" })).toBeVisible();
      expect(within(strip).getByRole("button", { name: "Next page with the words" })).toBeDisabled();
      await user.click(within(strip).getByRole("button", { name: "Previous page with the words" }));
      expect(await screen.findByRole("img", { name: "Page 40" })).toBeVisible();
    });

    test("stays on this page when the words are on it", async () => {
      mockReader(pack, { searchHits: { ...ELSEWHERE, 118: { hits: 1, boxes: [box] } } });
      const { user } = renderAt(PATH);
      await screen.findByRole("img", { name: "Page 118" });
      await search(user, "chest");
      expect(await screen.findByText("Result 4 of 4")).toBeVisible();
      expect(screen.getByRole("img", { name: "Page 118" })).toBeVisible();
      expect(screen.getAllByTestId(/^search-hit-/)).toHaveLength(1);
    });

    test("the find bar says it is looking while the server searches", async () => {
      mockReader(pack);
      let answer: () => void = () => undefined;
      server.use(
        http.post(`/v1/cases/${CASE_ID}/search`, async () => {
          await new Promise<void>((done) => (answer = done));
          return json({ pages: [], total_hits: 0 });
        }),
      );
      const { user } = renderAt(PATH);
      await screen.findByRole("img", { name: "Page 118" });
      await search(user, "aspirin");
      expect(await screen.findByText("Finding…")).toBeVisible();
      answer();
      expect(await screen.findByText("We didn't find those words on any page.")).toBeVisible();
    });

    test("with More tools and the results open, passes axe", async () => {
      mockReader(pack, { searchHits: { ...ELSEWHERE, 118: { hits: 1, boxes: [box] } } });
      const { user, container } = renderAt(PATH);
      await screen.findByRole("img", { name: "Page 118" });
      await search(user, "chest");
      await screen.findByText("Result 4 of 4");
      await user.click(screen.getByRole("button", { name: "More" }));
      expect(await axeViolations(container)).toEqual([]);
    });
  });
});
