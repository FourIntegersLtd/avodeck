// Screen 09 (decision 0040, always on): a Clip button on the page toolbar, the box drawn over the page, the
// tray of clips kept so far, and faint boxes where clips were cut. Nothing reads a feature flag.
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { Schemas } from "../../foundation/platform-client";
import { fixturePack, launchPack } from "../../test/fixtures";
import { apiError, http, HttpResponse, server } from "../../test/api";
import { renderAt } from "../../test/render";
import { api as client, unwrap } from "../../foundation/platform-client";
import { claimResourceCache } from "../../foundation/lib/resourceCache";
import { forgetPages } from "../../foundation/lib/pageImageCache";
import { forgetView } from "./viewer";
import { forgetClipImages } from "./clips";
import { CASE_ID } from "./testData";
import { mockReader, moreTools, withPointerEvents, openTab } from "./testing";
import "./index";

beforeEach(async () => {
  withPointerEvents();
  forgetPages();
  forgetView();
  forgetClipImages();
  await Promise.resolve(); // the release of the last test's pictures settles before this test's mock is counted
  await Promise.resolve();
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:clip"), revokeObjectURL: vi.fn() }));
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(() => ({ left: 0, top: 0, width: 1000, height: 2000, right: 1000, bottom: 2000, x: 0, y: 0, toJSON: () => ({}) }));
});
afterEach(() => vi.restoreAllMocks());

/** Every picture gets its own object URL, so a clip picture's release can be told from the page's. */
function uniqueUrls() {
  let n = 0;
  vi.mocked(URL.createObjectURL).mockImplementation(() => `blob:picture-${++n}`);
}

/** The object URL of the first clip picture on the tray, once it has arrived. */
async function thumbUrl(): Promise<string> {
  let url = "";
  fireEvent.click(await screen.findByRole("button", { name: "My clips" }));
  await waitFor(() => {
    url = screen.getByRole("img", { name: "Clip from page 118" }).getAttribute("src") ?? "";
    expect(url).not.toBe("");
  });
  return url;
}

const PATH = `/cases/${CASE_ID}/read/118`;
const clip = (n: number, page: number, label = ""): Schemas["ClipOut"] => ({
  id: `c0000000-0000-4000-8000-00000000000${n}`,
  page_no: page,
  region: { x0: 0.1, y0: 0.2, x1: 0.6, y1: 0.4 },
  rotation: 0,
  label,
  width_px: 900,
  height_px: 400,
  sha256: "a".repeat(64),
  created_by: "p",
  created_at: "2026-11-17T10:00:00Z",
  removed_at: null,
});

describe.each([
  { name: "launch packs", pack: launchPack },
  { name: "fixture packs", pack: fixturePack },
])("Clips on the reader under the $name", ({ pack }: { pack: Schemas["CasePack"] }) => {
  test.each<{ when: string; flags: Record<string, boolean> }>([
    { when: "there is no flag row", flags: {} },
    { when: "the flag row is set off", flags: { clips: false } },
  ])("the Clip button and the tray show, and the list is asked for, when $when", async ({ flags }) => {
    const api = mockReader(pack, { flags, clips: [clip(1, 118, "Blood test")] });
    const { user } = renderAt(PATH);
    await screen.findByRole("toolbar", { name: "Page view" });
    expect(within(await moreTools(user)).getByRole("menuitemcheckbox", { name: "Clip" })).toBeInTheDocument();
    await user.keyboard("{Escape}");
    await openTab(user, "My clips");
    expect(await screen.findByRole("region", { name: "Clips" })).toBeInTheDocument();
    expect(api.clipLists).toBeGreaterThan(0);
  });

  test("Clip under More switches the tool on and off", async () => {
    mockReader(pack, {});
    const { user } = renderAt(PATH);
    const clipRow = async () => within(await moreTools(user)).getByRole("menuitemcheckbox", { name: "Clip" });
    const row = await clipRow();
    expect(row).toHaveAttribute("aria-checked", "false");
    expect(screen.queryByTestId("clip-surface")).not.toBeInTheDocument();
    await user.click(row);
    expect(screen.getByTestId("clip-surface")).toBeInTheDocument();
    const again = await clipRow();
    expect(again).toHaveAttribute("aria-checked", "true");
    await user.click(again);
    expect(screen.queryByTestId("clip-surface")).not.toBeInTheDocument();
  });

  test("a drawn box is saved for this page and the tray shows it at once", async () => {
    const api = mockReader(pack, {});
    const { user } = renderAt(PATH);
    await user.click(within(await moreTools(user)).getByRole("menuitemcheckbox", { name: "Clip" }));
    const surface = screen.getByTestId("clip-surface");
    fireEvent.pointerDown(surface, { clientX: 100, clientY: 400, button: 0, pointerId: 1 });
    fireEvent.pointerMove(surface, { clientX: 600, clientY: 800, pointerId: 1 });
    fireEvent.pointerUp(surface, { clientX: 600, clientY: 800, pointerId: 1 });
    await user.type(screen.getByRole("textbox", { name: "Name (optional)" }), "Blood test");
    await user.click(screen.getByRole("button", { name: "Save clip" }));
    await waitFor(() => expect(api.clipPosts).toHaveLength(1));
    expect(api.clipPosts[0]).toEqual({ page: 118, body: { region: { x0: 0.1, y0: 0.2, x1: 0.6, y1: 0.4 }, label: "Blood test", turn: 0 } });
    await openTab(user, "My clips");
    const tray = await screen.findByRole("region", { name: "Clips" });
    expect(await within(tray).findByText("Blood test")).toBeInTheDocument();
    expect(screen.getByTestId("clip-surface")).toBeInTheDocument(); // still ready for the next clip
  });

  test("a clip is saved with the turn the page is shown in, not the one last saved for the page", async () => {
    const api = mockReader(pack, {});
    const { user } = renderAt(PATH);
    await user.click(within(await moreTools(user)).getByRole("menuitem", { name: "Turn page" }));
    await user.click(within(await moreTools(user)).getByRole("menuitemcheckbox", { name: "Clip" }));
    const surface = screen.getByTestId("clip-surface");
    fireEvent.pointerDown(surface, { clientX: 100, clientY: 400, button: 0, pointerId: 1 });
    fireEvent.pointerMove(surface, { clientX: 600, clientY: 800, pointerId: 1 });
    fireEvent.pointerUp(surface, { clientX: 600, clientY: 800, pointerId: 1 });
    await user.click(screen.getByRole("button", { name: "Save clip" }));
    await waitFor(() => expect(api.clipPosts).toHaveLength(1));
    expect(api.clipPosts[0]!.body.turn).toBe(90);
    await user.click(within(await moreTools(user)).getByRole("menuitem", { name: "Turn page" })); // and turned again later: the mark follows the page
    await waitFor(() => expect(screen.getAllByTestId("clip-mark")).toHaveLength(1));
    const mark = screen.getByTestId("clip-mark");
    // Drawn 90 turned as x 0.1-0.6, y 0.2-0.4; shown 180 turned (90 more) it lies at x 0.6-0.8, y 0.1-0.6.
    expect(parseFloat(mark.style.left)).toBeCloseTo(60, 6);
    expect(parseFloat(mark.style.top)).toBeCloseTo(10, 6);
    expect(parseFloat(mark.style.width)).toBeCloseTo(20, 6);
    expect(parseFloat(mark.style.height)).toBeCloseTo(50, 6);
  });

  test("leaving the case releases the clip pictures", async () => {
    uniqueUrls();
    mockReader(pack, { clips: [clip(1, 118, "Blood test")] });
    const { unmount } = renderAt(PATH);
    const url = await thumbUrl();
    expect(URL.revokeObjectURL).not.toHaveBeenCalledWith(url);
    unmount();
    await waitFor(() => expect(URL.revokeObjectURL).toHaveBeenCalledWith(url));
  });

  test("the session ending releases the clip pictures", async () => {
    uniqueUrls();
    mockReader(pack, { clips: [clip(1, 118, "Blood test")] });
    renderAt(PATH);
    const url = await thumbUrl();
    const ended = { response: new Response(null, { status: 401 }), error: { error: { code: "session_expired" } } };
    await unwrap(Promise.resolve(ended)).catch(() => undefined);
    await waitFor(() => expect(URL.revokeObjectURL).toHaveBeenCalledWith(url));
  });

  test("a different person on this tab releases the clip pictures", async () => {
    uniqueUrls();
    mockReader(pack, { clips: [clip(1, 118, "Blood test")] });
    renderAt(PATH);
    const url = await thumbUrl();
    claimResourceCache("another-person"); // signed in elsewhere: this tab never saw a session end
    await waitFor(() => expect(URL.revokeObjectURL).toHaveBeenCalledWith(url));
  });

  test("signing out releases the clip pictures", async () => {
    uniqueUrls();
    mockReader(pack, { clips: [clip(1, 118, "Blood test")] });
    server.use(http.post("/v1/auth/sign-out", () => new HttpResponse(null, { status: 204 })));
    renderAt(PATH);
    const url = await thumbUrl();
    await unwrap(client.POST("/v1/auth/sign-out"));
    await waitFor(() => expect(URL.revokeObjectURL).toHaveBeenCalledWith(url));
  });

  test("a list that could not be loaded is not said to be empty", async () => {
    mockReader(pack, {});
    server.use(http.get("/v1/cases/:caseId/clips", () => apiError(500, "server_error")));
    const { user } = renderAt(PATH);
    await openTab(user, "My clips");
    const tray = await screen.findByRole("region", { name: "Clips" });
    expect(await within(tray).findByRole("alert", {}, { timeout: 4000 })).toHaveTextContent("We couldn't load your clips. Reload this page to try again.");
    expect(within(tray).queryByText(/No clips yet/)).toBeNull();
  });

  test("the tray asks for the list again when the window gets focus back", async () => {
    const api = mockReader(pack, {});
    const { user } = renderAt(PATH);
    await openTab(user, "My clips");
    await screen.findByRole("region", { name: "Clips" });
    const before = api.clipLists;
    fireEvent.focus(window);
    await waitFor(() => expect(api.clipLists).toBe(before + 1));
  });

  test("the tray asks again when the tab becomes visible, and not when it is hidden", async () => {
    const api = mockReader(pack, {});
    const { user } = renderAt(PATH);
    await openTab(user, "My clips");
    await screen.findByRole("region", { name: "Clips" });
    const before = api.clipLists;
    const state = vi.spyOn(document, "visibilityState", "get");
    state.mockReturnValue("hidden");
    fireEvent(document, new Event("visibilitychange"));
    state.mockReturnValue("visible");
    fireEvent(document, new Event("visibilitychange"));
    await waitFor(() => expect(api.clipLists).toBe(before + 1));
    await new Promise((done) => setTimeout(done, 50));
    expect(api.clipLists).toBe(before + 1);
  });

  test("with a flag row set off, coming back to the window still asks again", async () => {
    const api = mockReader(pack, { flags: { clips: false } });
    const { user } = renderAt(PATH);
    await openTab(user, "My clips");
    await screen.findByRole("region", { name: "Clips" });
    const before = api.clipLists;
    fireEvent.focus(window);
    await waitFor(() => expect(api.clipLists).toBe(before + 1));
  });

  test("saving a clip does not mark the page as read", async () => {
    const api = mockReader(pack, {});
    const { user } = renderAt(PATH);
    await user.click(within(await moreTools(user)).getByRole("menuitemcheckbox", { name: "Clip" }));
    const surface = screen.getByTestId("clip-surface");
    fireEvent.pointerDown(surface, { clientX: 100, clientY: 400, button: 0, pointerId: 1 });
    fireEvent.pointerMove(surface, { clientX: 600, clientY: 800, pointerId: 1 });
    fireEvent.pointerUp(surface, { clientX: 600, clientY: 800, pointerId: 1 });
    await user.click(screen.getByRole("button", { name: "Save clip" }));
    await waitFor(() => expect(api.clipPosts).toHaveLength(1));
    expect(api.reads).toHaveLength(0);
    expect(api.factRequests).toBe(0);
  });

  test("the tray lists clips newest first with their picture, page number and name", async () => {
    mockReader(pack, { clips: [clip(2, 40, "Letter"), clip(1, 118)] });
    const { user } = renderAt(PATH);
    await openTab(user, "My clips");
    const tray = await screen.findByRole("region", { name: "Clips" });
    const items = await within(tray).findAllByRole("listitem");
    expect(items).toHaveLength(2);
    expect(within(items[0]!).getByText("Letter")).toBeInTheDocument();
    expect(within(items[0]!).getByText("p.40")).toBeInTheDocument();
    expect(within(items[1]!).getByText("Untitled clip")).toBeInTheDocument();
    await waitFor(() => expect(within(items[0]!).getByRole("img", { name: "Clip from page 40" })).toHaveAttribute("src", "blob:clip"));
  });

  test("saved clips on this page show as faint boxes, and only this page's", async () => {
    mockReader(pack, { clips: [clip(1, 118), clip(2, 40)] });
    const { user } = renderAt(PATH);
    await openTab(user, "My clips");
    await screen.findByRole("region", { name: "Clips" });
    await waitFor(() => expect(screen.getAllByTestId("clip-mark")).toHaveLength(1));
  });

  test("opening a clip from another page goes to that page", async () => {
    mockReader(pack, { clips: [clip(2, 40, "Letter")] });
    const { user } = renderAt(PATH);
    await openTab(user, "My clips");
    await user.click(await screen.findByRole("button", { name: "p.40 Letter, open page" }));
    await waitFor(() => expect(screen.getByRole("textbox", { name: "Go to page" })).toHaveValue("40"));
  });

  test("opening a clip on this page outlines it", async () => {
    mockReader(pack, { clips: [clip(1, 118, "Blood test")] });
    const { user } = renderAt(PATH);
    await openTab(user, "My clips");
    await user.click(await screen.findByRole("button", { name: "p.118 Blood test, open page" }));
    await waitFor(() => expect(screen.getByTestId("clip-mark")).toHaveClass("rd-clipmark--open"));
  });

  test("each clip's open button has a name that contains the words shown on it (label in name)", async () => {
    mockReader(pack, { clips: [clip(1, 118, "Blood test"), clip(2, 40)] });
    const { user } = renderAt(PATH);
    await openTab(user, "My clips");
    const tray = await screen.findByRole("region", { name: "Clips" });
    const buttons = await within(tray).findAllByRole("button", { name: /open page$/ });
    expect(buttons).toHaveLength(2);
    for (const button of buttons) {
      const shown = (button.querySelector(".rd-cliptray__text")?.textContent ?? "").replace(/\s+/g, " ").trim();
      expect(shown).not.toBe("");
      expect(button.getAttribute("aria-label")).toContain(shown);
    }
    expect(within(tray).getByRole("button", { name: "p.40 Untitled clip, open page" })).toBeInTheDocument();
  });

  test("a clip can be renamed", async () => {
    const api = mockReader(pack, { clips: [clip(1, 118, "Blood test")] });
    const { user } = renderAt(PATH);
    await openTab(user, "My clips");
    await user.click(await screen.findByRole("button", { name: "Rename or remove Blood test" }));
    await user.click(screen.getByRole("menuitem", { name: "Rename" }));
    const box = screen.getByRole("textbox", { name: "Name (optional)" });
    await user.clear(box);
    await user.type(box, "Kidney test");
    await user.click(screen.getByRole("button", { name: "Save name" }));
    await waitFor(() => expect(api.clipRenames).toEqual([{ id: clip(1, 118).id, label: "Kidney test" }]));
    expect(await screen.findByText("Kidney test")).toBeInTheDocument();
  });

  test("removing a clip asks first, and Keep it changes nothing", async () => {
    const api = mockReader(pack, { clips: [clip(1, 118, "Blood test")] });
    const { user } = renderAt(PATH);
    await openTab(user, "My clips");
    await user.click(await screen.findByRole("button", { name: "Rename or remove Blood test" }));
    await user.click(screen.getByRole("menuitem", { name: "Remove" }));
    expect(screen.getByText("Remove this clip from your list?")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Keep it" }));
    expect(api.clipRemoves).toHaveLength(0);
    expect(screen.getByText("Blood test")).toBeInTheDocument();
  });

  test("removing a clip takes it out of the tray", async () => {
    const api = mockReader(pack, { clips: [clip(1, 118, "Blood test")] });
    const { user } = renderAt(PATH);
    await openTab(user, "My clips");
    await user.click(await screen.findByRole("button", { name: "Rename or remove Blood test" }));
    await user.click(screen.getByRole("menuitem", { name: "Remove" }));
    await user.click(screen.getByRole("button", { name: "Remove clip" }));
    await waitFor(() => expect(api.clipRemoves).toEqual([clip(1, 118).id]));
    await waitFor(() => expect(screen.queryByText("Blood test")).not.toBeInTheDocument());
  });
});
