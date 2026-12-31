// Screen 09: turning a page asks only for what belongs to that page. The answers about the whole case (the flags, the
// pages we couldn't read, the clips) are kept from page to page, and are still asked for again when they may have changed.
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { Schemas } from "../../foundation/platform-client";
import { apiError, http, json, server } from "../../test/api";
import { fixturePack, launchPack } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { forgetClipImages } from "./clips";
import { CASE_ID, pageDetail, queuePage, theCase } from "./testData";
import { mockReader, moreTools, openTab, stubPagePictures } from "./testing";
import "./index";

const CASE_PATH = `/v1/cases/${CASE_ID}`;
const OTHER_CASE = "55555555-5555-4555-8555-555555555555";
const clip = (n: number, page: number): Schemas["ClipOut"] => ({
  id: `c0000000-0000-4000-8000-00000000000${n}`,
  page_no: page,
  region: { x0: 0.1, y0: 0.2, x1: 0.6, y1: 0.4 },
  rotation: 0,
  label: "Blood test",
  width_px: 900,
  height_px: 400,
  sha256: "a".repeat(64),
  created_by: "p",
  created_at: "2026-11-17T10:00:00Z",
  removed_at: null,
});

/** Every request sent, as "METHOD path?query" with the case's own path left out. The strip's small pictures are not
 * noted: they are kept for the visit and arrive as the strip is scrolled, whichever page is open. */
let sent: string[] = [];
const note = ({ request }: { request: Request }) => {
  const { pathname, search } = new URL(request.url);
  if (search !== "?size=small") sent.push(`${request.method} ${pathname.replace(CASE_PATH, "")}${search}`);
};
const times = (line: string) => sent.filter((s) => s === line).length;

/** Waits until nothing more is being asked for. */
async function settled() {
  for (let seen = -1; seen !== sent.length; ) {
    seen = sent.length;
    await new Promise((done) => setTimeout(done, 80));
  }
}

/** Waits until this page is on screen and has everything it asked for. */
async function shows(page: number) {
  await waitFor(() => expect(screen.getByRole("textbox", { name: "Go to page" })).toHaveValue(String(page)));
  await settled();
}

const hardLink = (count: number) => screen.queryByRole("link", { name: new RegExp(`^${count} pages? we couldn't read`) });

beforeEach(() => {
  stubPagePictures();
  forgetClipImages();
  sent = [];
  server.events.on("request:start", note);
});
afterEach(() => {
  server.events.removeListener("request:start", note);
  vi.restoreAllMocks();
});

/** What a page already read asks for when it is turned to. */
const OWN_ANSWERS = [
  "GET /my-notes",
  "GET /pages/119",
  "GET /pages/119/facts",
  "GET /pages/119/image",
  "GET /pages?cursor=119&limit=1",
];

describe.each([
  { name: "launch packs", pack: launchPack },
  { name: "fixture packs", pack: fixturePack },
])("Turning a page under the $name", ({ pack }) => {
  const open = async (page: number) => {
    const view = renderAt(`/cases/${CASE_ID}/read/${page}`);
    await shows(page);
    const turnTo = async (n: number) => {
      sent = [];
      await view.router.navigate(`/cases/${CASE_ID}/read/${n}`);
      await shows(n);
    };
    return { ...view, turnTo };
  };

  test("to a page already read asks once each for that page's own answers, and nothing about the whole case", async () => {
    mockReader(pack, { alreadyRead: true, clips: [clip(1, 119)] });
    const { turnTo } = await open(118);
    expect(times("GET /pages/unreadable")).toBe(1);
    expect(times("GET /clips")).toBe(1);
    expect(times("GET /v1/feature-flags")).toBe(1);
    await turnTo(119);
    expect([...sent].sort()).toEqual(OWN_ANSWERS);
    // What the kept answers feed is on the page all the same.
    expect(hardLink(3)).toBeInTheDocument();
    expect(screen.getAllByTestId("clip-mark")).toHaveLength(1);
  });

  test("after a change to the case it also asks what that change may have touched, and no more: seven in all", async () => {
    mockReader(pack, { alreadyRead: true });
    const { user, turnTo } = await open(118);
    await user.click(within(await moreTools(user)).getByRole("menuitem", { name: "Turn page" }));
    await waitFor(() => expect(times("PUT /pages/118/turn")).toBe(1));
    await turnTo(119);
    expect([...sent].sort()).toEqual([...OWN_ANSWERS, "GET /focus-choice", "GET /progress"].sort());
    expect(sent).toHaveLength(7);
  });

  test("the address with no page number asks for neither list until a page opens", async () => {
    mockReader(pack, { alreadyRead: true });
    renderAt(`/cases/${CASE_ID}/read`);
    await shows(118);
    expect(times("GET /pages/unreadable")).toBe(1);
    expect(times("GET /clips")).toBe(1);
  });

  test("asking for a clearer copy brings the count of pages we couldn't read up to date, there and on the next page", async () => {
    mockReader(pack, { alreadyRead: true });
    const { user, turnTo } = await open(612);
    expect(hardLink(3)).toBeInTheDocument();
    await user.click(within(await moreTools(user)).getByRole("menuitem", { name: "Clearer copy" }));
    await waitFor(() => expect(hardLink(2)).toBeInTheDocument());
    await turnTo(613);
    expect(hardLink(2)).toBeInTheDocument();
  });

  test("coming back from the pages we couldn't read asks for them again", async () => {
    mockReader(pack, { alreadyRead: true });
    const { router } = await open(118);
    expect(hardLink(3)).toBeInTheDocument();
    await router.navigate(`/cases/${CASE_ID}/read/couldnt-read`);
    await waitFor(() => expect(screen.queryByRole("textbox", { name: "Go to page" })).not.toBeInTheDocument());
    await settled();
    server.use(http.get(`${CASE_PATH}/pages/unreadable`, () => json({ pages: [queuePage(612)], done: 0, total: 1, hard_pages: [] })));
    await router.navigate(`/cases/${CASE_ID}/read/119`);
    await shows(119);
    expect(hardLink(1)).toBeInTheDocument();
  });

  test("what another tab changed shows when this window is looked at again, on a page turned to", async () => {
    mockReader(pack, { alreadyRead: true });
    const { turnTo } = await open(118);
    await turnTo(119);
    server.use(
      http.get(`${CASE_PATH}/pages/unreadable`, () => json({ pages: [queuePage(612)], done: 0, total: 1, hard_pages: [] })),
      http.get(`${CASE_PATH}/clips`, () => json({ clips: [clip(1, 119)] })),
    );
    sent = [];
    fireEvent.focus(window);
    await waitFor(() => expect(hardLink(1)).toBeInTheDocument());
    await waitFor(() => expect(screen.getAllByTestId("clip-mark")).toHaveLength(1));
    await settled();
    expect([...sent].sort()).toEqual(["GET /clips", "GET /pages/unreadable"]);
  });

  test("a clip removed on one page is gone from the page turned to", async () => {
    const api = mockReader(pack, { alreadyRead: true, clips: [clip(1, 119)] });
    const { user, turnTo } = await open(118);
    await openTab(user, "My clips");
    await user.click(await screen.findByRole("button", { name: "Rename or remove Blood test" }));
    await user.click(screen.getByRole("menuitem", { name: "Remove" }));
    await user.click(screen.getByRole("button", { name: "Remove clip" }));
    await waitFor(() => expect(api.clipRemoves).toHaveLength(1));
    await settled();
    await turnTo(119);
    expect(screen.queryByTestId("clip-mark")).not.toBeInTheDocument();
  });

  test("a clip's picture is kept from page to page, and let go on leaving the reader", async () => {
    let made = 0;
    vi.mocked(URL.createObjectURL).mockImplementation(() => `blob:picture-${++made}`);
    mockReader(pack, { alreadyRead: true, clips: [clip(1, 118)] });
    const { user, router, turnTo } = await open(118);
    const picture = async () => {
      await openTab(user, "My clips");
      const img = await screen.findByRole("img", { name: "Clip from page 118" });
      await waitFor(() => expect(img).toHaveAttribute("src"));
      return img.getAttribute("src");
    };
    const url = await picture();
    await turnTo(119);
    expect(await picture()).toBe(url);
    expect(times(`GET /clips/${clip(1, 118).id}/image`)).toBe(0);
    expect(URL.revokeObjectURL).not.toHaveBeenCalledWith(url);
    await router.navigate(`/cases/${CASE_ID}/read/couldnt-read`);
    await waitFor(() => expect(URL.revokeObjectURL).toHaveBeenCalledWith(url));
  });

  test("a list that could not be loaded is asked for again on the next page", async () => {
    mockReader(pack, { alreadyRead: true });
    server.use(
      http.get(`${CASE_PATH}/pages/unreadable`, () => apiError(403, "forbidden"), { once: true }),
      http.get(`${CASE_PATH}/clips`, () => apiError(403, "forbidden"), { once: true }),
    );
    const { turnTo } = await open(118);
    expect(screen.queryByRole("link", { name: /we couldn't read/ })).not.toBeInTheDocument();
    server.use(http.get(`${CASE_PATH}/clips`, () => json({ clips: [clip(1, 119)] })));
    await turnTo(119);
    expect(hardLink(3)).toBeInTheDocument();
    expect(screen.getAllByTestId("clip-mark")).toHaveLength(1);
  });

  test("a clips list that failed to come back up to date is asked for again on the next page", async () => {
    const api = mockReader(pack, { alreadyRead: true, clips: [clip(1, 119)] });
    const { user, turnTo } = await open(118);
    await openTab(user, "My clips");
    await user.click(await screen.findByRole("button", { name: "Rename or remove Blood test" }));
    await user.click(screen.getByRole("menuitem", { name: "Remove" }));
    let refused = 0;
    server.use(
      http.get(`${CASE_PATH}/clips`, () => {
        refused += 1;
        return refused <= 2 ? apiError(503, "unavailable") : json({ clips: [] });
      }),
    );
    await user.click(screen.getByRole("button", { name: "Remove clip" }));
    await waitFor(() => expect(api.clipRemoves).toHaveLength(1));
    await waitFor(() => expect(refused).toBe(2), { timeout: 3000 }); // the request, and the one more try
    await turnTo(119);
    expect(times("GET /clips")).toBe(1);
    expect(screen.queryByTestId("clip-mark")).not.toBeInTheDocument();
  });

  test("the count of pages we couldn't read stays when asking again fails, and is asked for again on the next page", async () => {
    mockReader(pack, { alreadyRead: true });
    const { turnTo } = await open(118);
    expect(hardLink(3)).toBeInTheDocument();
    let failing = true;
    let refused = 0;
    server.use(
      http.get(`${CASE_PATH}/pages/unreadable`, () => {
        if (failing) refused += 1;
        return failing ? apiError(503, "unavailable") : json({ pages: [queuePage(612)], done: 0, total: 1, hard_pages: [] });
      }),
    );
    fireEvent.focus(window);
    await waitFor(() => expect(refused).toBeGreaterThan(0));
    await settled();
    expect(hardLink(3)).toBeInTheDocument();
    await waitFor(() => expect(refused).toBe(2), { timeout: 3000 });
    await settled();
    expect(hardLink(3)).toBeInTheDocument();
    failing = false;
    await turnTo(119);
    expect(hardLink(1)).toBeInTheDocument();
  });

  test("flags that fail to come back up to date keep their last answer: no finding opens by itself", async () => {
    mockReader(pack, { alreadyRead: true, flags: { verify_at_cite: true } });
    const { turnTo } = await open(118);
    const real = Date.now.bind(Date);
    vi.spyOn(Date, "now").mockImplementation(() => real() + 60_000); // past the time the flags are kept for
    server.use(http.get("/v1/feature-flags", () => apiError(503, "unavailable")));
    await turnTo(119);
    expect(times("GET /v1/feature-flags")).toBeGreaterThan(0);
    expect(await screen.findByRole("list", { name: "What we found on this page" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Correct" })).not.toBeInTheDocument();
  });

  test("another case never shows this case's clips or count, even while its own are on their way", async () => {
    mockReader(pack, { alreadyRead: true, clips: [clip(1, 118)] });
    const { router } = await open(118);
    expect(screen.getAllByTestId("clip-mark")).toHaveLength(1);
    const c = `/v1/cases/${OTHER_CASE}`;
    let answer = () => {};
    const held = new Promise<void>((done) => (answer = done));
    server.use(
      http.get(c, () => json(theCase({ id: OTHER_CASE, label: "Mr B" }))),
      http.get(`${c}/progress`, () => json({ read: 1, total: 200, seconds_left: 300 })),
      http.get(`${c}/my-notes`, () => json({ notes: [] })),
      http.get(`${c}/pages`, () => json({ pages: [], next_cursor: null })),
      http.get(`${c}/pages/118`, () => json(pageDetail(118))),
      http.get(`${c}/pages/118/facts`, () => apiError(423, "blind_read")),
      http.get(`${c}/pages/118/image`, () => apiError(404, "not_found")),
      http.get(`${c}/pages/unreadable`, async () => {
        await held;
        return json({ pages: [queuePage(612)], done: 0, total: 1, hard_pages: [] });
      }),
      http.get(`${c}/clips`, async () => {
        await held;
        return json({ clips: [] });
      }),
    );
    await router.navigate(`/cases/${OTHER_CASE}/read/118`);
    await screen.findByText("Mr B");
    await waitFor(() => expect(sent).toContain(`GET ${c}/clips`));
    await shows(118);
    expect(screen.queryByTestId("clip-mark")).not.toBeInTheDocument();
    expect(hardLink(3)).not.toBeInTheDocument();
    answer();
    await waitFor(() => expect(hardLink(1)).toBeInTheDocument());
  });
});
