// S16 with the `clips` flag (decision 0040): the clips panel beside the sections, pictures placed between a section's
// paragraphs, and the save that sends them. With the flag off the screen is exactly as before and asks for no clips.
import { screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { Schemas } from "../../foundation/platform-client";
import { apiError, http, HttpResponse, json, server } from "../../test/api";
import { CASE_A } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { flagsOn } from "../setup/testing";
import { etagged, sectionKeys, sectionLabel, serve } from "./testing";
import { REPORT_MESSAGES as M } from "./words";

const url = `/cases/${CASE_A}/report`;
const KEY = sectionKeys("launch")[0]!;
const NAME = sectionLabel("launch", KEY);
const C1 = "c0000000-0000-4000-8000-000000000001";
const C2 = "c0000000-0000-4000-8000-000000000002";

const clipOut = (id: string, page: number, label = "", removed: string | null = null): Schemas["ClipOut"] => ({
  id, page_no: page, region: { x0: 0.1, y0: 0.2, x1: 0.6, y1: 0.4 }, rotation: 0, label, width_px: 900, height_px: 400,
  sha256: "a".repeat(64), created_by: "p", created_at: "2026-11-17T10:00:00Z", removed_at: removed,
});

beforeEach(() => {
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:clip"), revokeObjectURL: vi.fn() }));
});
afterEach(() => vi.restoreAllMocks());

/** Stubs the clip list (asked with what query) and the pictures; the section is loaded as given. */
function serveClips(body: string, clipRefs: Array<{ clip_id: string; caption?: string | null }>, clips = [clipOut(C1, 118, "Blood test")], version = 5) {
  const out = serve("launch");
  const asked: string[] = [];
  server.use(
    http.get("/v1/cases/:caseId/clips", ({ request }) => {
      const search = new URL(request.url).search;
      asked.push(search);
      return json({ clips: clips.filter((c) => c.removed_at === null || search.includes("include_removed=true")) });
    }),
    http.get("/v1/cases/:caseId/clips/:clipId/image", () => new HttpResponse(new Uint8Array([1, 2, 3]), { headers: { "content-type": "image/jpeg" } })),
    http.get("/v1/cases/:caseId/report/sections/:key", () => etagged({ key: KEY, body, citations: [], clip_refs: clipRefs, version }, version)),
    http.put("/v1/cases/:caseId/report/sections/:key", async ({ request }) => (await out.record(request), etagged({ key: KEY, body, citations: [], clip_refs: clipRefs, version: version + 1 }, version + 1))),
  );
  return { ...out, asked };
}

async function openEditor(user: ReturnType<typeof renderAt>["user"]) {
  await user.click(await screen.findByRole("button", { name: `${M["report.report.section.edit"]} ${NAME}` }));
}

const save = (user: ReturnType<typeof renderAt>["user"]) => user.click(screen.getByRole("button", { name: M["report.report.section.save"]! }));

test("with the flag off there is no clips panel and no request, and the section is saved exactly as before", async () => {
  const body = "First.\n\n[[clip:1]]\n\nSecond.";
  const { sent, asked } = serveClips(body, [{ clip_id: C1 }]);
  const { user } = renderAt(url);
  await openEditor(user);
  const box = await screen.findByLabelText(`Your words for ${NAME}`);
  expect(box).toHaveValue(body);
  expect(screen.queryByRole("region", { name: "Clips" })).toBeNull();
  expect(screen.queryByRole("figure")).toBeNull();
  await save(user);
  await waitFor(() => expect(sent.at(-1)?.body).toEqual({ body, citations: [] }));
  expect(asked).toEqual([]);
});

test("with the flag on the clips panel lists the clips beside the sections, asks for removed ones too, and can be hidden", async () => {
  const { asked } = serveClips("Words.", [], [clipOut(C1, 118, "Blood test"), clipOut(C2, 7, "Old scan", "2026-11-16T10:00:00Z")]);
  flagsOn("clips");
  const { user } = renderAt(url);
  const panel = await screen.findByRole("region", { name: "Clips" });
  expect(await within(panel).findByText("Blood test")).toBeInTheDocument();
  expect(within(panel).queryByText("Old scan")).toBeNull(); // a clip taken off the tray is not offered again
  expect(asked.some((q) => q.includes("include_removed=true"))).toBe(true);
  await user.click(screen.getByRole("button", { name: M["report.report.clips.hide"]! }));
  expect(screen.queryByRole("region", { name: "Clips" })).toBeNull();
  await user.click(screen.getByRole("button", { name: M["report.report.clips.show"]! }));
  expect(await screen.findByRole("region", { name: "Clips" })).toBeInTheDocument();
});

const seeing = (state: "visible" | "hidden") => Object.defineProperty(document, "visibilityState", { value: state, configurable: true });

test("the clip list is asked again when the tab becomes visible or the window gets focus, and not while hidden", async () => {
  const { asked } = serveClips("Words.", []);
  flagsOn("clips");
  renderAt(url);
  await waitFor(() => expect(asked.length).toBeGreaterThanOrEqual(2));
  await new Promise((r) => setTimeout(r, 50));
  const first = asked.length;
  seeing("hidden");
  document.dispatchEvent(new Event("visibilitychange"));
  await new Promise((r) => setTimeout(r, 50));
  expect(asked.length).toBe(first);
  seeing("visible");
  document.dispatchEvent(new Event("visibilitychange"));
  await waitFor(() => expect(asked.length).toBeGreaterThan(first));
  const second = asked.length;
  window.dispatchEvent(new Event("focus"));
  await waitFor(() => expect(asked.length).toBeGreaterThan(second));
});

test("a clip added on the reading screen shows on the panel when you come back to this tab", async () => {
  const added = clipOut(C2, 7, "New scan");
  const clips = [clipOut(C1, 118, "Blood test")];
  serveClips("Words.", []);
  server.use(http.get("/v1/cases/:caseId/clips", () => json({ clips })));
  flagsOn("clips");
  renderAt(url);
  const panel = await screen.findByRole("region", { name: "Clips" });
  expect(await within(panel).findByText("Blood test")).toBeInTheDocument();
  clips.push(added);
  seeing("visible");
  document.dispatchEvent(new Event("visibilitychange"));
  expect(await within(panel).findByText("New scan")).toBeInTheDocument();
});

test("the picture object URLs made for the screen are revoked when the screen goes", async () => {
  serveClips("A.\n\n[[clip:1]]\n\nB.", [{ clip_id: C1 }]);
  flagsOn("clips");
  const { user, unmount } = renderAt(url);
  await openEditor(user);
  expect(await within(await screen.findByRole("figure")).findByRole("img", { name: "Blood test" })).toHaveAttribute("src", "blob:clip");
  expect(URL.revokeObjectURL).not.toHaveBeenCalled();
  unmount();
  await waitFor(() => expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:clip"));
});

test("a picture sits between two text boxes, its caption is saved with the section, and the body stays one string", async () => {
  const body = "First.\n\n[[clip:1]]\n\nSecond.";
  const { sent } = serveClips(body, [{ clip_id: C1, caption: "The result" }]);
  flagsOn("clips");
  const { user } = renderAt(url);
  await openEditor(user);
  const figure = await screen.findByRole("figure");
  expect(within(figure).getByText("Figure, page 118")).toBeInTheDocument();
  expect(await within(figure).findByRole("img", { name: "Blood test" })).toHaveAttribute("src", "blob:clip");
  expect(screen.getByLabelText(`Your words for ${NAME}, part 1 of 2`)).toHaveValue("First.");
  expect(screen.getByLabelText(`Your words for ${NAME}, part 2 of 2`)).toHaveValue("Second.");
  const caption = within(figure).getByLabelText("Caption (optional)");
  expect(caption).toHaveValue("The result");
  await user.type(caption, " today");
  await save(user);
  await waitFor(() => expect(sent.at(-1)?.body).toEqual({ body, citations: [], clip_refs: [{ clip_id: C1, caption: "The result today" }] }));
});

test("Add to report puts the clip where the cursor was and saves the marker with the clip", async () => {
  const { sent } = serveClips("Some words.", []);
  flagsOn("clips");
  const { user } = renderAt(url);
  await openEditor(user);
  const box = await screen.findByLabelText(`Your words for ${NAME}`);
  await user.click(box);
  await user.click(await screen.findByRole("button", { name: "Add to report: Blood test" }));
  expect(await screen.findByRole("figure")).toBeInTheDocument();
  await save(user);
  await waitFor(() => expect(sent.at(-1)?.body).toEqual({ body: "Some words.\n\n[[clip:1]]", citations: [], clip_refs: [{ clip_id: C1 }] }));
});

test("a placed picture whose clip was taken off the tray still shows, and a missing one says so", async () => {
  const body = "A.\n\n[[clip:1]]\n\n[[clip:2]]\n\nB.";
  serveClips(body, [{ clip_id: C1 }, { clip_id: C2 }], [clipOut(C1, 118, "Blood test", "2026-11-16T10:00:00Z")]);
  flagsOn("clips");
  const { user } = renderAt(url);
  await openEditor(user);
  const figures = await screen.findAllByRole("figure");
  expect(within(figures[0]!).getByText("Figure, page 118")).toBeInTheDocument();
  expect(within(figures[1]!).getByText("This clip is no longer available.")).toBeInTheDocument();
});

test("Open page on a figure opens the reader at the page the clip was cut from", async () => {
  serveClips("A.\n\n[[clip:1]]\n\nB.", [{ clip_id: C1 }]);
  flagsOn("clips");
  const { user, router } = renderAt(url);
  await openEditor(user);
  await user.click(await screen.findByRole("button", { name: "Open page" }));
  await waitFor(() => expect(router.state.location.pathname).toBe(`/cases/${CASE_A}/read/118`));
});

const TEXT = (key: string, number: number) => M[`report.report.section.${key}` as keyof typeof M]!.replace("{{number}}", String(number));

test.each([
  ["not_alone", 2],
  ["unknown_marker", 3],
  ["unused_ref", 1],
  ["numbering", 2],
])("a refused save (clip_markers, %s) says what is wrong with that picture in plain words and keeps what you typed", async (problem, marker) => {
  serveClips("Some words.", []);
  server.use(http.put("/v1/cases/:caseId/report/sections/:key", () => apiError(409, "clip_markers", { problems: [{ code: problem, marker }] })));
  flagsOn("clips");
  const { user } = renderAt(url);
  await openEditor(user);
  await user.type(await screen.findByLabelText(`Your words for ${NAME}`), " More.");
  await save(user);
  expect(await screen.findByText(TEXT(`clip_markers.${problem}`, marker), { exact: false })).toBeInTheDocument();
  expect(screen.getByLabelText(`Your words for ${NAME}`)).toHaveValue("Some words. More.");
});

test("a refused save with several problems says each of them, each once", async () => {
  serveClips("Some words.", []);
  const problems = [{ code: "not_alone", marker: 1 }, { code: "numbering", marker: 2 }, { code: "not_alone", marker: 3 }];
  server.use(http.put("/v1/cases/:caseId/report/sections/:key", () => apiError(409, "clip_markers", { problems })));
  flagsOn("clips");
  const { user } = renderAt(url);
  await openEditor(user);
  await user.type(await screen.findByLabelText(`Your words for ${NAME}`), " More.");
  await save(user);
  expect(await screen.findByText(TEXT("clip_markers.not_alone", 1), { exact: false })).toBeInTheDocument();
  expect(screen.getByText(TEXT("clip_markers.numbering", 2), { exact: false })).toBeInTheDocument();
  expect(screen.queryByText(TEXT("clip_markers.not_alone", 3), { exact: false })).toBeNull();
});

test("a refused save naming a picture that is not this case's says which one", async () => {
  serveClips("Some words.", []);
  server.use(http.put("/v1/cases/:caseId/report/sections/:key", () => apiError(409, "clip_unknown", { clip: 2 })));
  flagsOn("clips");
  const { user } = renderAt(url);
  await openEditor(user);
  await user.type(await screen.findByLabelText(`Your words for ${NAME}`), " More.");
  await save(user);
  expect(await screen.findByText(TEXT("clip_unknown", 2))).toBeInTheDocument();
});

test("choosing the saved words after a clash also takes the saved pictures", async () => {
  serveClips("Words", [], [clipOut(C1, 118, "Blood test")]);
  let gets = 0;
  server.use(
    http.get("/v1/cases/:caseId/report/sections/:key", () => (gets++ === 0 ? etagged({ key: KEY, body: "Words", citations: [], clip_refs: [], version: 5 }, 5) : etagged({ key: KEY, body: "Theirs\n\n[[clip:1]]", citations: [], clip_refs: [{ clip_id: C1 }], version: 7 }, 7))),
    http.put("/v1/cases/:caseId/report/sections/:key", () => apiError(412, "stale")),
  );
  flagsOn("clips");
  const { user } = renderAt(url);
  await openEditor(user);
  await user.type(await screen.findByLabelText(`Your words for ${NAME}`), " more");
  await save(user);
  await user.click(await screen.findByRole("button", { name: M["report.report.section.stale_saved"]! }));
  expect(await screen.findByRole("figure")).toBeInTheDocument();
});
