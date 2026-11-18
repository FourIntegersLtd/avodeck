// Report prose with clips placed between its paragraphs (decision 0040). The body stays one string (the single
// source of truth); this splits it at the clip markers and shows text box, figure, text box. With no clip marker it
// renders one text box through `renderText`, exactly the box the screen had before.
import { useDroppable } from "@dnd-kit/core";
import { forwardRef, Fragment, useCallback, useContext, useEffect, useImperativeHandle, useLayoutEffect, useMemo, useRef, type ReactNode } from "react";
import { t } from "../i18n";
import { Button } from "./Button";
import { ClipImage } from "./ClipImage";
import {
  blocks,
  editSegment,
  moveClip,
  removeClip,
  segmentStart,
  setCaption,
  splitBody,
  stripClipMarkers,
  CAPTION_MAX,
  type ClipRef,
} from "./clipText";
import { PlacingContext, type ClipInfo, type LoadClipImage, type Point, type ProseCaret, type SectionRegistration } from "./clipPlacingContext";
import { cx } from "./cx";
import { TextField } from "./TextField";

export type { ClipInfo, LoadClipImage, ProseCaret } from "./clipPlacingContext";

/** What `renderText` is given for each text box. */
export interface ProseTextBox {
  /** Position of this box among the pieces of the body (figures count too). */
  index: number;
  /** Which text box this is, from 0, and how many there are. */
  ordinal: number;
  count: number;
  value: string;
  onChange: (value: string) => void;
  onFocus: () => void;
  /** Attach to the textarea so the caret can be found (DictationBox takes it as `textareaRef`). */
  textRef: (el: HTMLTextAreaElement | null) => void;
  readOnly: boolean;
}

export interface ProseWithFiguresProps {
  body: string;
  /** The n-th ref names the clip at marker `[[clip:n]]`. */
  clipRefs: ClipRef[];
  onChange: (body: string, clipRefs: ClipRef[]) => void;
  renderText: (box: ProseTextBox) => ReactNode;
  /** Every clip this person can place; a ref whose clip is missing shows as no longer available. */
  clips: readonly ClipInfo[];
  loadImage: LoadClipImage;
  /** Shows the page the clip was cut from. With none, figures have no Open page button. */
  onOpenPage?: (pageNo: number) => void;
  /** Tells this section from the others on the screen. */
  sectionKey: string;
  /** What the section is called, for "Clip added after paragraph 3 in Findings". */
  label?: string;
  readOnly?: boolean;
}

/** What a screen can ask of a section: where the caret is, and to put words there (a citation, say). */
export interface ProseWithFiguresHandle {
  /** The text box last used and the caret in it; null if no text box has been used yet. */
  getCaret(): ProseCaret | null;
  /** Puts `text` at the caret of the last text box used (replacing a selection); with none used, at the end of the
   * last text box. Reports the new body through `onChange` and keeps the caret after the words. */
  insertAtCaret(text: string): void;
  /** The caret as a position in the whole body, read while `onChange` is being told of a change (the box already
   * holds the new words); null if no text box has been used yet. */
  getBodyCaret(): number | null;
  /** Puts the caret at `offset` in `body`, the body the screen is about to show in place of the one just reported:
   * for a screen that tidies what was typed (a changed body would otherwise send the caret to the end of the box). */
  placeCaret(body: string, offset: number): void;
}

export const ProseWithFigures = forwardRef<ProseWithFiguresHandle, ProseWithFiguresProps>(function ProseWithFigures(props, handleRef) {
  const { body, clipRefs, onChange, renderText, clips, loadImage, onOpenPage, sectionKey, readOnly = false } = props;
  const placing = useContext(PlacingContext);
  const segments = useMemo(() => splitBody(body), [body]);
  const textEls = useRef(new Map<number, HTMLTextAreaElement>());
  const lastFocus = useRef<number | null>(null);
  const pendingCaret = useRef<{ index: number; offset: number } | null>(null);
  const container = useRef<HTMLDivElement | null>(null);
  const heightBefore = useRef(0);
  const latest = useRef(props);
  latest.current = props;

  const caretNow = useCallback((): ProseCaret | null => {
    const index = lastFocus.current;
    if (index === null) return null;
    const el = textEls.current.get(index);
    const segs = splitBody(latest.current.body);
    const seg = segs[index];
    if (!el || !seg || seg.kind !== "text") return null;
    const offset = Math.min(el.selectionStart ?? seg.text.length, seg.text.length);
    return { segment: index, offset, bodyOffset: segmentStart(segs, index) + offset };
  }, []);

  const typed = useCallback((index: number, text: string) => {
    const { body: current, clipRefs: refs, onChange: report } = latest.current;
    report(editSegment(current, index, stripClipMarkers(text)), refs);
  }, []);

  useImperativeHandle(
    handleRef,
    () => ({
      getCaret: caretNow,
      getBodyCaret() {
        const index = lastFocus.current;
        const el = index === null ? undefined : textEls.current.get(index);
        if (index === null || !el) return null;
        return segmentStart(splitBody(latest.current.body), index) + (el.selectionStart ?? el.value.length);
      },
      placeCaret(next: string, offset: number) {
        const segs = splitBody(next);
        let found: { index: number; offset: number } | null = null;
        segs.forEach((seg, index) => {
          if (seg.kind !== "text") return;
          const start = segmentStart(segs, index);
          if (offset >= start && (found === null || offset <= start + seg.text.length)) {
            found = { index, offset: Math.min(offset - start, seg.text.length) };
          }
        });
        pendingCaret.current = found;
      },
      insertAtCaret(text: string) {
        const segs = splitBody(latest.current.body);
        const asked = lastFocus.current;
        const index = asked !== null && segs[asked]?.kind === "text" ? asked : segs.length - 1;
        const seg = segs[index];
        if (!seg || seg.kind !== "text") return;
        const el = textEls.current.get(index);
        const used = asked !== null && index === asked;
        const from = used ? Math.min(el?.selectionStart ?? seg.text.length, seg.text.length) : seg.text.length;
        const to = used ? Math.min(Math.max(el?.selectionEnd ?? from, from), seg.text.length) : from;
        pendingCaret.current = { index, offset: from + text.length };
        typed(index, seg.text.slice(0, from) + text + seg.text.slice(to));
      },
    }),
    [caretNow, typed],
  );

  // After words are put at the caret, the caret goes after them.
  useLayoutEffect(() => {
    const want = pendingCaret.current;
    if (!want) return;
    pendingCaret.current = null;
    const el = textEls.current.get(want.index);
    if (el) {
      el.focus();
      el.setSelectionRange(want.offset, want.offset);
    }
  });

  const registration = useMemo<SectionRegistration>(
    () => ({
      get label() {
        return latest.current.label;
      },
      get readOnly() {
        return Boolean(latest.current.readOnly);
      },
      getBody: () => latest.current.body,
      getRefs: () => latest.current.clipRefs,
      onChange: (b, r) => latest.current.onChange(b, r),
      getCaret: caretNow,
      gapAt(point: Point) {
        const gaps = container.current?.querySelectorAll<HTMLElement>("[data-gap]");
        if (!gaps || gaps.length === 0) return null;
        let best: { gap: number; distance: number } | null = null;
        gaps.forEach((el) => {
          const r = el.getBoundingClientRect();
          const distance = Math.abs(point.y - (r.top + r.bottom) / 2);
          if (!best || distance < best.distance) best = { gap: Number(el.dataset.gap), distance };
        });
        return (best as { gap: number } | null)?.gap ?? null;
      },
    }),
    [caretNow],
  );

  const register = placing?.register;
  useEffect(() => (register ? register(sectionKey, registration) : undefined), [register, sectionKey, registration]);
  const touch = placing?.touch;
  useEffect(() => touch?.()); // the refs may have changed: the tray's "In report" tags follow

  const { setNodeRef } = useDroppable({ id: sectionKey, data: { sectionKey }, disabled: readOnly || !placing });
  const attach = useCallback(
    (el: HTMLDivElement | null) => {
      container.current = el;
      setNodeRef(el);
    },
    [setNodeRef],
  );

  const dropView = !readOnly && placing?.dragging != null && placing.hover?.sectionKey === sectionKey;
  // The drop view must not make the section shorter under the pointer: keep the height it had.
  useLayoutEffect(() => {
    const el = container.current;
    if (!el) return;
    if (dropView) {
      el.style.minHeight = `${heightBefore.current}px`;
      return () => {
        el.style.minHeight = "";
      };
    }
    heightBefore.current = el.offsetHeight;
    return undefined;
  }, [dropView]);

  const info = (n: number) => {
    const ref = clipRefs[n - 1];
    return { ref, clip: ref ? clips.find((c) => c.id === ref.clip_id) : undefined };
  };

  function apply(next: { body: string; refs: ClipRef[] }, say?: string) {
    onChange(next.body, next.refs);
    if (say) placing?.announce(say);
  }

  const textCount = segments.filter((s) => s.kind === "text").length;
  let ordinal = 0;

  if (dropView) {
    const bs = blocks(body);
    const open = placing?.hover?.gap ?? null;
    return (
      <div ref={attach} className={cx("av-figures", "av-figures--drop")} role="group" aria-label={t("clips.drop_view_label")}>
        {Array.from({ length: bs.length + 1 }, (_, g) => {
          const block = bs[g];
          const found = block?.kind === "clip" ? info(block.n) : null;
          return (
            <Fragment key={g}>
              <div className="av-figures__gap" data-gap={g} data-active={open === g ? "true" : undefined}>
                {open === g && <span className="av-figures__gap-label">{t("clips.drop_here")}</span>}
              </div>
              {block?.kind === "text" && <p className="av-figures__still">{body.slice(block.start, block.end)}</p>}
              {block?.kind === "clip" && (
                <div className="av-figures__still av-figures__still--figure">
                  {found?.clip ? (
                    <>
                      <ClipImage clipId={found.clip.id} loadImage={loadImage} alt="" className="av-figures__thumb" />
                      <span>{t("clips.figure_page", { page: found.clip.pageNo })}</span>
                    </>
                  ) : (
                    <span>{t("clips.unavailable")}</span>
                  )}
                </div>
              )}
            </Fragment>
          );
        })}
      </div>
    );
  }

  const bs = blocks(body);
  return (
    <div ref={attach} className="av-figures">
      {segments.map((seg, index) => {
        if (seg.kind === "text") {
          const box: ProseTextBox = {
            index,
            ordinal: ordinal++,
            count: textCount,
            value: seg.text,
            onChange: (value) => typed(index, value),
            onFocus: () => {
              lastFocus.current = index;
              placing?.setLastFocused(sectionKey);
            },
            textRef: (el) => {
              if (el) textEls.current.set(index, el);
              else textEls.current.delete(index);
            },
            readOnly,
          };
          return <Fragment key={`text-${index}`}>{renderText(box)}</Fragment>;
        }
        const { ref, clip } = info(seg.n);
        const at = bs.findIndex((b) => b.kind === "clip" && b.n === seg.n);
        return (
          <figure key={`clip-${index}`} className="av-figure" data-clip-n={seg.n}>
            {clip && ref ? (
              <>
                <ClipImage clipId={clip.id} loadImage={loadImage} alt={clip.label || t("clips.figure_alt", { page: clip.pageNo })} />
                <figcaption className="av-figure__ref">{t("clips.figure_page", { page: clip.pageNo })}</figcaption>
                {readOnly ? (
                  ref.caption && <p className="av-figure__caption">{ref.caption}</p>
                ) : (
                  <TextField
                    label={t("clips.caption_label")}
                    name={`caption-${sectionKey}-${index}`}
                    maxLength={CAPTION_MAX}
                    value={ref.caption ?? ""}
                    onChange={(e) => apply(setCaption(body, clipRefs, seg.n, e.target.value))}
                  />
                )}
              </>
            ) : (
              <p className="av-figure__gone">{t("clips.unavailable")}</p>
            )}
            {!readOnly && (
              <div className="av-figure__actions">
                {clip && (
                  <>
                    <Button variant="secondary" disabled={at <= 0} onClick={() => apply(moveClip(body, clipRefs, seg.n, "up"), t("clips.announce_moved_up"))}>
                      {t("clips.move_up")}
                    </Button>
                    <Button variant="secondary" disabled={at < 0 || at >= bs.length - 1} onClick={() => apply(moveClip(body, clipRefs, seg.n, "down"), t("clips.announce_moved_down"))}>
                      {t("clips.move_down")}
                    </Button>
                  </>
                )}
                <Button variant="danger" onClick={() => apply(removeClip(body, clipRefs, seg.n), t("clips.announce_removed"))}>
                  {t("clips.remove")}
                </Button>
                {clip && onOpenPage && (
                  <Button variant="outline" onClick={() => onOpenPage(clip.pageNo)}>
                    {t("clips.open_page")}
                  </Button>
                )}
              </div>
            )}
          </figure>
        );
      })}
    </div>
  );
});
