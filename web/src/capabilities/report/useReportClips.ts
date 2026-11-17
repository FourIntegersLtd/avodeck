// The clips S16 shows (decision 0040): the ones still on the tray (the panel) and every clip a report may print,
// including ones taken off the tray since (a placed figure keeps its picture). The server decides which is which: it
// gives the tray list by default and the others with `include_removed`. Pictures are the bytes FastAPI streams, turned
// into object URLs for this screen only and released when it closes. Nothing is asked while the flag is off. The list is
// asked again when the tab becomes visible or the window gets focus (no timer).
import { useCallback, useEffect, useMemo, useRef } from "react";
import { useResource } from "../../foundation/lib/useResource";
import { api, unwrap } from "../../foundation/platform-client";
import type { ClipInfo, LoadClipImage } from "../../foundation/ui";

const info = (c: { id: string; page_no: number; label: string }): ClipInfo => ({ id: c.id, pageNo: c.page_no, label: c.label || null });

export function useReportClips(caseId: string, on: boolean): { tray: ClipInfo[]; known: ClipInfo[]; loadImage: LoadClipImage } {
  const path = { params: { path: { case_id: caseId } } };
  const tray = useResource(() => (on ? unwrap(api.GET("/v1/cases/{case_id}/clips", path)).then((r) => r.clips.map(info)) : Promise.resolve([] as ClipInfo[])), [caseId, on]);
  const all = useResource(
    () => (on ? unwrap(api.GET("/v1/cases/{case_id}/clips", { params: { path: { case_id: caseId }, query: { include_removed: true } } })).then((r) => r.clips.map(info)) : Promise.resolve([] as ClipInfo[])),
    [caseId, on],
  );
  // A clip cut on the reading screen shows here when you come back: asked again when the tab becomes visible or the
  // window gets focus. Event-driven, no timer.
  const again = useRef(() => {});
  again.current = () => {
    tray.reload();
    all.reload();
  };
  useEffect(() => {
    if (!on) return;
    const back = () => {
      if (document.visibilityState === "visible") again.current();
    };
    const focused = () => again.current();
    document.addEventListener("visibilitychange", back);
    window.addEventListener("focus", focused);
    return () => {
      document.removeEventListener("visibilitychange", back);
      window.removeEventListener("focus", focused);
    };
  }, [on]);
  const made = useRef(new Map<string, Promise<string>>());
  useEffect(() => {
    const kept = made.current;
    return () => {
      kept.forEach((url) => url.then((u) => URL.revokeObjectURL(u)).catch(() => undefined));
      kept.clear();
    };
  }, [caseId]);
  const loadImage = useCallback<LoadClipImage>(
    (clipId) => {
      const seen = made.current.get(clipId);
      if (seen) return seen;
      const url = unwrap(api.GET("/v1/cases/{case_id}/clips/{clip_id}/image", { params: { path: { case_id: caseId, clip_id: clipId } }, parseAs: "blob" })).then((blob) => URL.createObjectURL(blob as Blob));
      made.current.set(clipId, url);
      url.catch(() => {
        if (made.current.get(clipId) === url) made.current.delete(clipId);
      });
      return url;
    },
    [caseId],
  );
  const empty = useMemo(() => [] as ClipInfo[], []);
  return { tray: tray.data ?? empty, known: all.data ?? empty, loadImage };
}
