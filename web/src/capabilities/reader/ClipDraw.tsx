// The clip tool's drawing layer (decision 0040). It sits over the page exactly as it is shown, so the box is
// measured in fractions of what the expert sees, whatever the zoom, scroll or turn. Draw by dragging, or click one
// corner and then the opposite one; grab the box to move it, a handle to resize it; arrow keys nudge it, Shift and an
// arrow resize it, Enter gives a starter box, Escape throws the box away (and, with none, leaves the tool).
// Saving is the caller's: this layer only says where, and an optional name.
import { useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { createPortal } from "react-dom";
import { errorMessage } from "../../foundation/lib/errors";
import { Button } from "../../foundation/ui";
import { big, fractionAt, HANDLES, moved, nudged, region, resized, spanned, STARTER, type Clip, type Handle, type Rect, turnRect } from "./clips";
import { w } from "./words";

interface Props {
  /** Saves the box (fractions of the page as shown) and the name; rejects when the server refuses. */
  onSave: (box: Rect, label: string) => Promise<void>;
  /** The expert is done clipping (Cancel with nothing drawn, or Escape twice). */
  onDone: () => void;
  /** Where the name box and buttons go (a row above the page); without it they follow the page layer. */
  barHost?: HTMLElement | null;
}

type Point = { x: number; y: number };
type Gesture =
  | { kind: "draw"; from: Point; startX: number; startY: number; moved: boolean }
  | { kind: "move"; from: Point; rect: Rect }
  | { kind: "resize"; handle: Handle; rect: Rect };

const pct = (v: number) => `${v * 100}%`;
const place = (r: Rect) => ({ left: pct(r.x0), top: pct(r.y0), width: pct(r.x1 - r.x0), height: pct(r.y1 - r.y0) });
const DRAG_PIXELS = 4; // less than this between pressing and letting go is a click, not a drag

export function ClipDraw({ onSave, onDone, barHost }: Props) {
  const surface = useRef<HTMLDivElement>(null);
  const gesture = useRef<Gesture | null>(null);
  const [box, setBox] = useState<Rect | null>(null);
  const [anchor, setAnchor] = useState<Point | null>(null);
  const [label, setLabel] = useState("");
  const [status, setStatus] = useState<"idle" | "saving" | "saved" | "failed">("idle");
  const [problem, setProblem] = useState<string | null>(null);

  const where = (e: PointerEvent): Point => fractionAt(surface.current!.getBoundingClientRect(), e.clientX, e.clientY);
  const forget = () => {
    setBox(null);
    setAnchor(null);
  };

  function down(e: PointerEvent<HTMLDivElement>) {
    if (e.button !== 0) return;
    const p = where(e);
    const target = e.target as HTMLElement;
    const handle = target.closest<HTMLElement>("[data-handle]")?.dataset.handle as Handle | undefined;
    try {
      surface.current?.setPointerCapture(e.pointerId);
    } catch {
      /* a pointer that cannot be captured still draws while it stays over the page */
    }
    setStatus((s) => (s === "saved" ? "idle" : s));
    if (box && handle) gesture.current = { kind: "resize", handle, rect: box };
    else if (box && target.closest("[data-testid='clip-box']")) gesture.current = { kind: "move", from: p, rect: box };
    else {
      // A second click after one corner is the opposite corner; otherwise this starts a new box.
      const from = anchor ?? p;
      gesture.current = { kind: "draw", from, startX: e.clientX, startY: e.clientY, moved: false };
      setBox(anchor ? spanned(from, p) : null);
    }
    e.preventDefault();
  }

  function drag(e: PointerEvent<HTMLDivElement>) {
    const g = gesture.current;
    if (!g) return;
    const p = where(e);
    if (g.kind === "resize") setBox(resized(g.rect, g.handle, p));
    else if (g.kind === "move") setBox(moved(g.rect, p.x - g.from.x, p.y - g.from.y));
    else {
      if (!g.moved && Math.abs(e.clientX - g.startX) + Math.abs(e.clientY - g.startY) >= DRAG_PIXELS) g.moved = true;
      if (g.moved || anchor) setBox(spanned(g.from, p));
    }
  }

  function up(e: PointerEvent<HTMLDivElement>) {
    const g = gesture.current;
    gesture.current = null;
    if (!g) return;
    if (g.kind === "draw") {
      const p = where(e);
      const drawn = spanned(g.from, p);
      if ((g.moved || anchor) && big(drawn)) {
        setBox(drawn);
        setAnchor(null);
      } else if (!g.moved && !anchor) {
        setAnchor(g.from); // a click: the first corner
        setBox(null);
      } else {
        setBox(null);
      }
    }
    surface.current?.focus();
  }

  function keys(e: KeyboardEvent<HTMLDivElement>) {
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    let handled = true;
    if (e.key === "Escape") {
      if (box || anchor) forget();
      else onDone();
    } else if ((e.key === "Enter" || e.key === " ") && !box) setBox(STARTER);
    else if (box && e.key.startsWith("Arrow")) setBox(nudged(box, e.key, e.shiftKey));
    else handled = false;
    if (handled) {
      e.preventDefault();
      e.stopPropagation(); // the page's own keys (arrows turn pages) must not also fire
    }
  }

  async function save() {
    if (!box || !big(box) || status === "saving") return;
    setStatus("saving");
    setProblem(null);
    try {
      await onSave(region(box), label.trim());
    } catch (error) {
      setStatus("failed");
      setProblem(errorMessage(error));
      return;
    }
    forget();
    setLabel("");
    setStatus("saved");
    surface.current?.focus();
  }

  function cancel() {
    if (box || anchor) {
      forget();
      setStatus("idle");
      setProblem(null);
    } else onDone();
  }

  const bar = (
    <div
      className="rd-clipbar"
      role="group"
      aria-label={w("clips.bar")}
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.stopPropagation();
          e.preventDefault();
          cancel();
        }
      }}
    >
      <p className="rd-clipbar__hint" role="status">
        {status === "saved" ? w("clips.saved") : box ? w("clips.adjust") : anchor ? w("clips.second_corner") : w("clips.hint")}
      </p>
      <input className="rd-clipbar__name" type="text" maxLength={120} aria-label={w("clips.name")} placeholder={w("clips.name")} value={label} onChange={(e) => setLabel(e.target.value)} />
      <Button variant="primary" disabled={!box || !big(box) || status === "saving"} onClick={save}>
        {w("clips.save")}
      </Button>
      <Button variant="outline" onClick={cancel}>
        {w("clips.cancel")}
      </Button>
      {problem && (
        <p className="rd-clipbar__problem" role="alert">
          {problem}
        </p>
      )}
    </div>
  );

  return (
    <>
      <div ref={surface} className="rd-clip" data-testid="clip-surface" role="group" tabIndex={0} aria-label={w("clips.draw_label")} onPointerDown={down} onPointerMove={drag} onPointerUp={up} onPointerCancel={up} onKeyDown={keys}>
        {anchor && !box && <span className="rd-clip__corner" style={{ left: pct(anchor.x), top: pct(anchor.y) }} aria-hidden="true" />}
        {box && (
          <div className="rd-clipbox" data-testid="clip-box" style={place(box)}>
            {HANDLES.map((h) => (
              <span key={h} className={`rd-clipbox__handle rd-clipbox__handle--${h}`} data-handle={h} aria-hidden="true" />
            ))}
          </div>
        )}
      </div>
      {barHost ? createPortal(bar, barHost) : bar}
    </>
  );
}

/** Faint boxes where clips were cut from this page; the one being looked at is outlined. Drawn in the page as shown. */
export function ClipMarks({ clips, pageNo, turn, open }: { clips: Clip[]; pageNo: number; turn: number; open: string | null }) {
  return (
    <>
      {clips
        .filter((c) => c.page_no === pageNo && !c.removed_at)
        .map((c) => (
          <div key={c.id} data-testid="clip-mark" className={c.id === open ? "rd-clipmark rd-clipmark--open" : "rd-clipmark"} style={place(turnRect(c.region, (((turn - c.rotation) % 360) + 360) % 360))} aria-hidden="true" />
        ))}
    </>
  );
}
