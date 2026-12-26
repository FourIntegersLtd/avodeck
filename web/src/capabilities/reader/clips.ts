// Clips (decision 0040): a picture of part of a page, cut on the server and kept for the report. This file holds the
// geometry of the box the expert draws (all in fractions 0 to 1 of the page as shown, whatever the zoom or turn), the
// calls to the server, and the picture of a clip for other screens. The server cuts; the browser only says where.
import { useCallback, useEffect, useRef } from "react";
import { onForgetPages } from "../../foundation/lib/pageImageCache";
import { api, unwrap, type Schemas } from "../../foundation/platform-client";
import { useResource } from "../../foundation/lib/useResource";

export type Clip = Schemas["ClipOut"];
export interface Rect {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
}
export type Handle = "n" | "s" | "e" | "w" | "ne" | "nw" | "se" | "sw";

/** The smallest a clip may be, each way, as a share of the page (the server refuses less). */
export const MIN_SIDE = 0.02;
/** One arrow press moves or resizes the box by this share of the page. */
export const NUDGE = 0.005;
export const HANDLES: Handle[] = ["nw", "n", "ne", "e", "se", "s", "sw", "w"];

const clamp = (v: number, lo = 0, hi = 1) => Math.min(hi, Math.max(lo, v));
const round = (v: number) => Math.round(v * 1e6) / 1e6;

/** Where a pointer is on the page, as fractions of the shown page's box (kept inside the page). */
export function fractionAt(box: { left: number; top: number; width: number; height: number }, clientX: number, clientY: number) {
  if (box.width <= 0 || box.height <= 0) return { x: 0, y: 0 };
  return { x: clamp((clientX - box.left) / box.width), y: clamp((clientY - box.top) / box.height) };
}

/** The box with these two opposite corners. */
export function spanned(a: { x: number; y: number }, b: { x: number; y: number }): Rect {
  return { x0: Math.min(a.x, b.x), y0: Math.min(a.y, b.y), x1: Math.max(a.x, b.x), y1: Math.max(a.y, b.y) };
}

/** Big enough to keep (within rounding). */
export const big = (r: Rect) => r.x1 - r.x0 >= MIN_SIDE - 1e-9 && r.y1 - r.y0 >= MIN_SIDE - 1e-9;

/** The box with one edge or corner dragged to the pointer; it never gets smaller than the least. */
export function resized(r: Rect, handle: Handle, p: { x: number; y: number }): Rect {
  const out = { ...r };
  if (handle.includes("w")) out.x0 = Math.min(p.x, r.x1 - MIN_SIDE);
  if (handle.includes("e")) out.x1 = Math.max(p.x, r.x0 + MIN_SIDE);
  if (handle.includes("n")) out.y0 = Math.min(p.y, r.y1 - MIN_SIDE);
  if (handle.includes("s")) out.y1 = Math.max(p.y, r.y0 + MIN_SIDE);
  return { x0: clamp(out.x0), y0: clamp(out.y0), x1: clamp(out.x1), y1: clamp(out.y1) };
}

/** The box shifted by this much, kept inside the page. */
export function moved(r: Rect, dx: number, dy: number): Rect {
  const w = r.x1 - r.x0;
  const h = r.y1 - r.y0;
  const x0 = clamp(r.x0 + dx, 0, 1 - w);
  const y0 = clamp(r.y0 + dy, 0, 1 - h);
  return { x0, y0, x1: x0 + w, y1: y0 + h };
}

/** An arrow key: moves the box, or with Shift moves its bottom-right corner (the box grows or shrinks). */
export function nudged(r: Rect, key: string, resize: boolean): Rect {
  const dx = key === "ArrowLeft" ? -NUDGE : key === "ArrowRight" ? NUDGE : 0;
  const dy = key === "ArrowUp" ? -NUDGE : key === "ArrowDown" ? NUDGE : 0;
  if (!resize) return moved(r, dx, dy);
  return resized(r, "se", { x: r.x1 + dx, y: r.y1 + dy });
}

/** A box drawn on the page turned one way, as it lies when the page is turned `by` more degrees clockwise (0, 90, 180, 270). */
export function turnRect(r: Rect, by: number): Rect {
  switch (((by % 360) + 360) % 360) {
    case 90:
      return { x0: 1 - r.y1, y0: r.x0, x1: 1 - r.y0, y1: r.x1 };
    case 180:
      return { x0: 1 - r.x1, y0: 1 - r.y1, x1: 1 - r.x0, y1: 1 - r.y0 };
    case 270:
      return { x0: r.y0, y0: 1 - r.x1, x1: r.y1, y1: 1 - r.x0 };
    default:
      return r;
  }
}

/** A starter box in the middle of the page, for someone who draws with the keyboard. */
export const STARTER: Rect = { x0: 0.3, y0: 0.35, x1: 0.7, y1: 0.65 };

/** What is sent to the server: the box, tidied to six places. */
export const region = (r: Rect): Rect => ({ x0: round(r.x0), y0: round(r.y0), x1: round(r.x1), y1: round(r.y1) });

const pathOf = (caseId: string) => ({ params: { path: { case_id: caseId } } });

/** `turn` is how the page is shown while the box is drawn (clockwise degrees); the server cuts in that turn. */
export async function saveClip(caseId: string, pageNo: number, box: Rect, label: string, turn: number): Promise<Clip> {
  return unwrap(
    api.POST("/v1/cases/{case_id}/pages/{page_no}/clips", {
      params: { path: { case_id: caseId, page_no: pageNo } },
      body: { region: region(box), label: label.trim() || null, turn: turn as 0 | 90 | 180 | 270 },
    }),
  );
}

export async function renameClip(caseId: string, clipId: string, label: string): Promise<Clip> {
  return unwrap(api.PATCH("/v1/cases/{case_id}/clips/{clip_id}", { params: { path: { case_id: caseId, clip_id: clipId } }, body: { label: label.trim() } }));
}

export async function removeClip(caseId: string, clipId: string): Promise<void> {
  await unwrap(api.DELETE("/v1/cases/{case_id}/clips/{clip_id}", { params: { path: { case_id: caseId, clip_id: clipId } } }));
}

/** Asks again when this window is looked at again: another tab or a colleague may have changed the answer (events, no timer). */
export function useOnReturn(reload: () => void) {
  useEffect(() => {
    const again = () => {
      if (document.visibilityState !== "hidden") reload();
    };
    window.addEventListener("focus", again);
    document.addEventListener("visibilitychange", again);
    return () => {
      window.removeEventListener("focus", again);
      document.removeEventListener("visibilitychange", again);
    };
  }, [reload]);
}

/** Remembers whether the last request passed to `note` failed: a resource that still shows an older answer reports no error. */
export function useLastAsked() {
  const failed = useRef(false);
  const note = useCallback(<T,>(asked: Promise<T>): Promise<T> => {
    asked.then(() => (failed.current = false), () => (failed.current = true));
    return asked;
  }, []);
  return { failed, note };
}

/** The case's clips, newest first. */
export function useClips(caseId: string) {
  const { failed, note } = useLastAsked();
  const found = useResource(() => note(unwrap(api.GET("/v1/cases/{case_id}/clips", pathOf(caseId)))).then((r) => r.clips), [caseId]);
  const { reload } = found;
  useOnReturn(reload);
  return { clips: found.data ?? [], reload, loading: found.loading, error: found.error, failed };
}

// A clip's picture for any screen (the tray, a figure in the report): the bytes FastAPI streams become an object URL,
// kept for the next look. Nothing is written to disk and nothing outlives the tab (the server sends no-store).
const pictures = new Map<string, Promise<string>>();

/** The object URL of a clip's picture, fetched once per tab. */
export function clipImage(caseId: string, clipId: string): Promise<string> {
  const key = `${caseId}/${clipId}`;
  const seen = pictures.get(key);
  if (seen) return seen;
  const url = unwrap(api.GET("/v1/cases/{case_id}/clips/{clip_id}/image", { params: { path: { case_id: caseId, clip_id: clipId } }, parseAs: "blob" })).then((blob) => URL.createObjectURL(blob as Blob));
  pictures.set(key, url);
  url.catch(() => {
    if (pictures.get(key) === url) pictures.delete(key);
  });
  return url;
}

/** Releases every kept clip picture (leaving the case, or a test). */
export function forgetClipImages() {
  for (const url of pictures.values()) url.then((made) => URL.revokeObjectURL(made)).catch(() => undefined);
  pictures.clear();
}

// Kept no longer than the page pictures: a session that ends, signing out, or a different person on the tab leaves no
// patient's picture in memory behind it.
onForgetPages(forgetClipImages);
