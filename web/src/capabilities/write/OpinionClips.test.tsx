// S15 Your opinion with clips (decision 0040, always on): the expert's saved clips sit beside the text, can be placed
// between paragraphs, and are saved with the opinion as `clip_refs`. Nothing reads a feature flag. The browser asks
// only FastAPI for the pictures (rule 4).
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { apiError, http, HttpResponse, json, server } from "../../test/api";
import { CASE_A } from "../../test/fixtures";
import { axeViolations, renderAt } from "../../test/render";
import { chip, FACT_1, ok, opinionOut, PAGE_1, Q1, serve, workspace, type PackRun, seen } from "./testing";
import { WRITE_MESSAGES as M } from "./words";

const url = `/cases/${CASE_A}/opinion?q=${Q1}`;
const CLIP_1 = "c0000000-0000-4000-8000-000000000001";
const CLIP_2 = "c0000000-0000-4000-8000-000000000002";
const BODY = "First paragraph.\n[[clip:1]]\nSecond paragraph.";
const JPEG = Uint8Array.from([0xff, 0xd8, 0xff, 0xd9]);

const clip = (id: string, page: number, label: string, over: Record<string, unknown> = {}) => ({
  id, page_no: page, region: { x0: 0.1, y0: 0.2, x1: 0.6, y1: 0.4 }, rotation: 0, label, width_px: 900, height_px: 400,
  sha256: "a".repeat(64), created_by: "p", created_at: "2026-11-17T10:00:00Z", removed_at: null, ...over,
});

let made = 0;
beforeEach(() => {
  made = 0;
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => `blob:clip-${++made}`), revokeObjectURL: vi.fn() }));
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

/** The screen under a pack, the flags answer as asked (none by default: clips need no flag), and the clips routes counting what they are asked. */
function setup(run: PackRun, opts: { flag?: boolean; clips?: ReturnType<typeof clip>[]; opinion?: Parameters<typeof opinionOut>[0] } = {}) {
  const base = serve(run, { workspace: workspace(run, { opinion: opinion(opts.opinion) }) });
  const asked = { lists: 0, images: [] as string[], includeRemoved: [] as (string | null)[] };
  server.use(
    http.get("/v1/feature-flags", () => json({ flags: opts.flag === undefined ? {} : { clips: opts.flag } })),
    http.get("/v1/cases/:caseId/clips", ({ request }) => {
      asked.lists += 1;
      asked.includeRemoved.push(new URL(request.url).searchParams.get("include_removed"));
      const all = opts.clips ?? [];
      return json({ clips: new URL(request.url).searchParams.get("include_removed") === "true" ? all : all.filter((c) => !c.removed_at) });
    }),
    http.get("/v1/cases/:caseId/clips/:id/image", ({ params }) => {
      asked.images.push(String(params.id));
      return new HttpResponse(JPEG, { headers: { "content-type": "image/jpeg" } });
    }),
  );
  return { ...base, asked };
}

function opinion(over: Parameters<typeof opinionOut>[0] = {}) {
  return over === undefined ? null : Object.keys(over).length ? opinionOut(over) : null;
}

function saveStub(sent: ReturnType<typeof serve>["sent"], record: ReturnType<typeof serve>["record"], fail?: () => Response) {
  server.use(http.put("/v1/cases/:caseId/questions/:q/opinion", async ({ request }) => {
    await record(request);
    if (fail) return fail();
    const body = sent.at(-1)!.body as { body: string; citation_refs: []; clip_refs?: [] };
    return ok(opinionOut({ body: body.body, citation_refs: body.citation_refs, clip_refs: body.clip_refs ?? [], version: 2 }), 2);
  }));
}

/** The clips section starts closed: its heading button opens it, and the panel is inside. */
const openClips = async () => {
  fireEvent.click(await screen.findByRole("button", { name: /^Clips/ }));
  return screen.findByRole("region", { name: "Clips" });
};

const saved: Parameters<typeof opinionOut>[0] = { body: BODY, clip_refs: [{ clip_id: CLIP_1, caption: "The drug list" }] };

describe.each<PackRun>(["launch", "fixture"])("under the %s packs", (run) => {
  test.each([undefined, false])("with the flags saying %s a panel lists the clips and the clips are asked for", async (flag) => {
    const { asked } = setup(run, { flag, clips: [clip(CLIP_1, 118, "Blood test")], opinion: { body: BODY } });
    renderAt(url);
    const panel = await openClips();
    expect(await within(panel).findByText("Blood test")).toBeInTheDocument();
    expect(await screen.findByRole("figure")).toBeInTheDocument(); // the marker is a picture, not words
    expect(asked.lists).toBeGreaterThan(0);
  });

  test("a panel lists the clips, and an opinion with a clip shows it between its two paragraphs", async () => {
    const { asked } = setup(run, { clips: [clip(CLIP_1, 118, "Blood test"), clip(CLIP_2, 40, "Letter")], opinion: saved });
    const { container } = renderAt(url);
    const panel = await openClips();
    expect(await within(panel).findByText("Blood test")).toBeInTheDocument();
    expect(within(panel).getByText("Letter")).toBeInTheDocument();
    const boxes = await screen.findAllByRole("textbox", { name: new RegExp(M["write.opinion.editor"]!) });
    expect(boxes.map((b) => (b as HTMLTextAreaElement).value)).toEqual(["First paragraph.", "Second paragraph."]);
    const figure = await screen.findByRole("figure");
    expect(within(figure).getByRole("img")).toHaveAttribute("src", expect.stringMatching(/^blob:/));
    expect(within(figure).getByDisplayValue("The drug list")).toBeInTheDocument();
    expect(asked.images).toContain(CLIP_1);
    expect(asked.includeRemoved).toContain("true"); // a clip already placed shows even if it was removed since
    expect(container.querySelector("img[src^='http'], img[src*='storage'], img[src*='s3']")).toBeNull();
    expect(await axeViolations(container)).toEqual([]);
  });

  test("a clip that was removed since it was placed still shows in the text, but is not offered in the panel", async () => {
    setup(run, { clips: [clip(CLIP_1, 118, "Blood test", { removed_at: "2026-11-17T11:00:00Z" })], opinion: saved });
    renderAt(url);
    const figure = await screen.findByRole("figure");
    expect(within(figure).getByRole("img")).toBeInTheDocument();
    const panel = await openClips();
    expect(within(panel).queryByText("Blood test")).not.toBeInTheDocument();
  });
});

test("Add to report places the clip and the next save sends clip_refs with the marker in the text", async () => {
  const { sent, record } = setup("launch", { clips: [clip(CLIP_1, 118, "Blood test")], opinion: { body: "One paragraph." } });
  saveStub(sent, record);
  vi.useFakeTimers({ shouldAdvanceTime: true });
  renderAt(url);
  const panel = await openClips();
  const add = await within(panel).findByRole("button", { name: /Add to report: Blood test/ });
  expect(add.className).toMatch(/av-button/);
  fireEvent.focus(screen.getByLabelText(M["write.opinion.editor"]!)); // the click path places it where the caret was last
  fireEvent.click(add);
  expect(await screen.findByRole("figure")).toBeInTheDocument();
  await act(async () => { await vi.advanceTimersByTimeAsync(5100); });
  await waitFor(() => expect(sent).toHaveLength(1));
  const body = sent[0]!.body as { body: string; clip_refs: { clip_id: string }[] };
  expect(body.clip_refs).toEqual([{ clip_id: CLIP_1 }]);
  expect(body.body).toMatch(/^One paragraph\.\n+\[\[clip:1\]\]\n*/);
});

test("closing and opening Clips keeps the placed clip and what the panel shows", async () => {
  setup("launch", { clips: [clip(CLIP_1, 118, "Blood test")], opinion: saved });
  renderAt(url);
  await screen.findByRole("figure");
  const panel = await openClips();
  expect(within(panel).getByText("In report")).toBeInTheDocument();
  const heading = screen.getByRole("button", { name: "Clips 1" });
  fireEvent.click(heading);
  expect(screen.queryByRole("region", { name: "Clips" })).not.toBeInTheDocument();
  expect(screen.getByRole("figure")).toBeInTheDocument();
  fireEvent.click(heading);
  const again = screen.getByRole("region", { name: "Clips" });
  expect(within(again).getByText("Blood test")).toBeInTheDocument();
  expect(within(again).getByText("In report")).toBeInTheDocument();
});

test("with no clips the heading says 0", async () => {
  setup("launch", { clips: [] });
  renderAt(url);
  expect(await screen.findByRole("button", { name: "Clips 0" })).toBeInTheDocument();
});

test.each([undefined, false])("with the flags saying %s a save carries clip_refs", async (flag) => {
  const { sent, record } = setup("launch", { flag, clips: [clip(CLIP_1, 118, "Blood test")], opinion: { body: "Start", version: 4 } });
  saveStub(sent, record);
  vi.useFakeTimers({ shouldAdvanceTime: true });
  renderAt(url);
  fireEvent.change(await screen.findByLabelText(M["write.opinion.editor"]!), { target: { value: "Start more" } });
  await act(async () => { await vi.advanceTimersByTimeAsync(5100); });
  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]!.body).toMatchObject({ clip_refs: [] });
});

test("a fact chip puts its marker at the caret in whichever box was last used, and the clip stays in place", async () => {
  const { sent, record } = setup("launch", { clips: [clip(CLIP_1, 118, "Blood test")], opinion: saved });
  saveStub(sent, record);
  const { user } = renderAt(url);
  await screen.findByRole("figure"); // the clips have been read: the text is now in two boxes
  const boxes = await screen.findAllByRole("textbox", { name: new RegExp(M["write.opinion.editor"]!) });
  const second = boxes[1] as HTMLTextAreaElement;
  await user.click(second);
  second.setSelectionRange(7, 7);
  await user.click(screen.getByRole("button", { name: /Bleeding for 3 weeks/ }));
  await waitFor(() => {
    const after = screen.getAllByRole("textbox", { name: new RegExp(M["write.opinion.editor"]!) }).map((b) => seen((b as HTMLTextAreaElement).value));
    expect(after).toEqual(["First paragraph.", "Second (page 118)paragraph."]);
  });
  expect(screen.getByRole("figure")).toBeInTheDocument();
  await user.tab();
  await waitFor(() => expect(sent.at(-1)?.body).toMatchObject({
    citation_refs: [{ fact_id: FACT_1, page_id: PAGE_1, quote_verbatim: chip().quote_verbatim }],
    clip_refs: [{ clip_id: CLIP_1, caption: "The drug list" }],
  }));
  expect((sent.at(-1)!.body as { body: string }).body).toBe("First paragraph.\n[[clip:1]]\nSecond [[cite:1]]paragraph.");
});

test("Open page on a figure opens the reader at the page the clip was cut from", async () => {
  setup("launch", { clips: [clip(CLIP_1, 118, "Blood test")], opinion: saved });
  const { user, router } = renderAt(url);
  const figure = await screen.findByRole("figure");
  await user.click(within(figure).getByRole("button", { name: "Open page" }));
  await waitFor(() => expect(router.state.location.pathname).toBe(`/cases/${CASE_A}/read/118`));
});

test("pictures are made from what FastAPI sends, and their object URLs are revoked when the screen goes", async () => {
  setup("launch", { clips: [clip(CLIP_1, 118, "Blood test")], opinion: saved });
  const { unmount } = renderAt(url);
  await screen.findByRole("figure");
  await waitFor(() => expect(URL.createObjectURL).toHaveBeenCalled());
  const created = (URL.createObjectURL as ReturnType<typeof vi.fn>).mock.results.map((r) => r.value as string);
  unmount();
  await waitFor(() => {
    const revoked = (URL.revokeObjectURL as ReturnType<typeof vi.fn>).mock.calls.map((c) => c[0] as string);
    for (const url of created) expect(revoked).toContain(url);
  });
});

describe("a clip made in the reader in another tab", () => {
  const onList = async (label: string) => within(await screen.findByRole("region", { name: "Clips" })).findByText(label);
  const openList = async (label: string) => within(await openClips()).findByText(label);
  const setVisibility = (state: "visible" | "hidden") =>
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => state });
  afterEach(() => setVisibility("visible"));

  test("appears when the tab becomes visible again, without a reload", async () => {
    const all = [clip(CLIP_1, 118, "Blood test")];
    const { asked } = setup("launch", { clips: all, opinion: { body: "One paragraph." } });
    renderAt(url);
    await openList("Blood test");
    expect(asked.lists).toBe(1);
    all.push(clip(CLIP_2, 40, "Letter"));
    setVisibility("hidden");
    act(() => void document.dispatchEvent(new Event("visibilitychange")));
    expect(asked.lists).toBe(1); // going away asks nothing
    setVisibility("visible");
    act(() => void document.dispatchEvent(new Event("visibilitychange")));
    expect(await onList("Letter")).toBeInTheDocument();
    expect(asked.lists).toBe(2);
  });

  test("appears when the window gets focus back", async () => {
    const all = [clip(CLIP_1, 118, "Blood test")];
    const { asked } = setup("launch", { clips: all, opinion: { body: "One paragraph." } });
    renderAt(url);
    await openList("Blood test");
    all.push(clip(CLIP_2, 40, "Letter"));
    act(() => void window.dispatchEvent(new Event("focus")));
    expect(await onList("Letter")).toBeInTheDocument();
    expect(asked.lists).toBe(2);
  });

  test("a list that cannot be fetched on return leaves the clips already shown", async () => {
    const all = [clip(CLIP_1, 118, "Blood test")];
    setup("launch", { clips: all, opinion: { body: "One paragraph." } });
    renderAt(url);
    await openList("Blood test");
    server.use(http.get("/v1/cases/:caseId/clips", () => apiError(500, "internal")));
    act(() => void window.dispatchEvent(new Event("focus")));
    await act(async () => { await new Promise((r) => setTimeout(r, 50)); });
    expect(screen.getByText("Blood test")).toBeInTheDocument();
  });

  test("nothing is asked on return after the screen has gone", async () => {
    const { asked } = setup("launch", { clips: [clip(CLIP_1, 118, "Blood test")], opinion: { body: "One paragraph." } });
    const { unmount } = renderAt(url);
    await openList("Blood test");
    unmount();
    const before = asked.lists;
    act(() => void window.dispatchEvent(new Event("focus")));
    expect(asked.lists).toBe(before);
  });
});

test("a save the server refuses over a clip says so in plain words and stops, naming nothing from the text", async () => {
  const { sent, record } = setup("launch", { clips: [clip(CLIP_1, 118, "Blood test")], opinion: saved });
  saveStub(sent, record, () => apiError(409, "clip_unknown", { clip: 1 }) as unknown as Response);
  vi.useFakeTimers({ shouldAdvanceTime: true });
  renderAt(url);
  await screen.findByRole("figure"); // the clips have been read: the text is now in two boxes
  const boxes = await screen.findAllByRole("textbox", { name: new RegExp(M["write.opinion.editor"]!) });
  fireEvent.change(boxes[0]!, { target: { value: "First paragraph, changed." } });
  await act(async () => { await vi.advanceTimersByTimeAsync(5100); });
  await waitFor(() => expect(sent).toHaveLength(1));
  expect(await screen.findByText(M["write.opinion.clip_refused"]!.replace("{{number}}", "1"))).toBeInTheDocument();
  await act(async () => { await vi.advanceTimersByTimeAsync(11000); });
  expect(sent).toHaveLength(1); // not tried again until the text changes
});

test("a save refused because the clips and the text disagree says what is wrong for each problem listed, in plain words", async () => {
  const { sent, record } = setup("launch", { clips: [clip(CLIP_1, 118, "Blood test")], opinion: saved });
  const problems = [
    { code: "not_alone", marker: 1 },
    { code: "unknown_marker", marker: 3 },
    { code: "numbering", marker: 2 },
    { code: "unused_ref", marker: 4 },
  ];
  saveStub(sent, record, () => apiError(409, "clip_markers", { reason: "not_alone", marker: 1, problems }) as unknown as Response);
  vi.useFakeTimers({ shouldAdvanceTime: true });
  renderAt(url);
  await screen.findByRole("figure");
  const boxes = await screen.findAllByRole("textbox", { name: new RegExp(M["write.opinion.editor"]!) });
  fireEvent.change(boxes[0]!, { target: { value: "First paragraph, changed." } });
  await act(async () => { await vi.advanceTimersByTimeAsync(5100); });
  await waitFor(() => expect(sent).toHaveLength(1));
  const first = M["write.opinion.clip_problem.not_alone"]!.replace("{{number}}", "1");
  const alert = await screen.findByText((content) => content.includes(first));
  for (const { code, marker } of problems) {
    expect(alert.textContent).toContain(M[`write.opinion.clip_problem.${code}`]!.replace("{{number}}", String(marker)));
  }
  expect(alert.textContent).not.toContain(M["write.opinion.clip_refused"]!.replace("{{number}}", "1"));
  await act(async () => { await vi.advanceTimersByTimeAsync(11000); });
  expect(sent).toHaveLength(1);
});

test("a clip_markers refusal with no list of problems still gets the general words", async () => {
  const { sent, record } = setup("launch", { clips: [clip(CLIP_1, 118, "Blood test")], opinion: saved });
  saveStub(sent, record, () => apiError(409, "clip_markers", { reason: "numbering", marker: 2 }) as unknown as Response);
  vi.useFakeTimers({ shouldAdvanceTime: true });
  renderAt(url);
  await screen.findByRole("figure");
  const boxes = await screen.findAllByRole("textbox", { name: new RegExp(M["write.opinion.editor"]!) });
  fireEvent.change(boxes[0]!, { target: { value: "First paragraph, changed." } });
  await act(async () => { await vi.advanceTimersByTimeAsync(5100); });
  await waitFor(() => expect(sent).toHaveLength(1));
  expect(await screen.findByText(M["write.opinion.clip_refused"]!.replace("{{number}}", "2"))).toBeInTheDocument();
});

test("the screen shows the checks for the words only: a clip line never appears as a flagged sentence", async () => {
  setup("launch", { clips: [clip(CLIP_1, 118, "Blood test")], opinion: { ...saved, lint: [] } });
  renderAt(url);
  await screen.findByRole("figure");
  expect(document.body.textContent).not.toContain("[[clip:");
});
