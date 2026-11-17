// The expert's saved clips for the opinion screen (decision 0040, flag `clips`): the list and the pictures, both
// through FastAPI (rule 4; the browser never sees a storage link). Nothing is asked while `enabled` is false.
// The pictures become object URLs made here and revoked when the screen goes.
import { useCallback, useEffect, useRef, useState } from "react";
import { api, unwrap } from "../../foundation/platform-client";
import type { ClipInfo, LoadClipImage } from "../../foundation/ui";

export interface WriteClips {
  /** Every clip of the case, removed ones too: a clip already placed keeps showing in the text. */
  all: ClipInfo[];
  /** The clips that can still be placed (not removed), for the tray. */
  tray: ClipInfo[];
  /** The list has been answered (or could not be): until then a placed clip is not yet known and must not be called missing. */
  loaded: boolean;
  loadImage: LoadClipImage;
}

export function useWriteClips(caseId: string, enabled: boolean): WriteClips {
  const [found, setFound] = useState<{ all: ClipInfo[]; tray: ClipInfo[]; loaded: boolean }>({ all: [], tray: [], loaded: false });
  const urls = useRef(new Map<string, Promise<string>>());

  useEffect(() => {
    if (!enabled) return;
    let current = true;
    let asked = 0;
    const fetchList = () => {
      const mine = ++asked; // an older answer never replaces a newer one
      unwrap(
        api.GET("/v1/cases/{case_id}/clips", {
          params: { path: { case_id: caseId }, query: { include_removed: true } },
        }),
      )
        .then(({ clips }) => {
          if (!current || mine !== asked) return;
          const info = (c: (typeof clips)[number]): ClipInfo => ({ id: c.id, pageNo: c.page_no, label: c.label ?? undefined });
          setFound({ all: clips.map(info), tray: clips.filter((c) => !c.removed_at).map(info), loaded: true });
        })
        .catch(() => {
          // The clips are an extra: the opinion is written and saved without them (and kept as shown on a later miss).
          if (current && mine === asked) setFound((f) => ({ ...f, loaded: true }));
        });
    };
    fetchList();
    // A clip made in the reader in another tab shows up when the person comes back to this one: events, no timer.
    const back = () => {
      if (document.visibilityState === "visible") fetchList();
    };
    document.addEventListener("visibilitychange", back);
    window.addEventListener("focus", back);
    return () => {
      current = false;
      document.removeEventListener("visibilitychange", back);
      window.removeEventListener("focus", back);
    };
  }, [caseId, enabled]);

  // Object URLs live as long as the screen and are revoked with it.
  useEffect(() => {
    const made = urls.current;
    return () => {
      for (const url of made.values()) void url.then((u) => URL.revokeObjectURL(u), () => undefined);
      made.clear();
    };
  }, [caseId]);

  const loadImage = useCallback<LoadClipImage>(
    (clipId) => {
      const known = urls.current.get(clipId);
      if (known) return known;
      const made = unwrap(
        api.GET("/v1/cases/{case_id}/clips/{clip_id}/image", {
          params: { path: { case_id: caseId, clip_id: clipId } },
          parseAs: "blob",
        }),
      ).then((blob) => URL.createObjectURL(blob as Blob));
      urls.current.set(clipId, made);
      made.catch(() => urls.current.delete(clipId));
      return made;
    },
    [caseId],
  );

  return { ...found, loadImage };
}
