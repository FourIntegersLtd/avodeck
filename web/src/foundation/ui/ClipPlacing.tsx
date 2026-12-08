// Places clips in report text (decision 0040). Wrap a screen in ClipPlacingProvider; every ProseWithFigures inside
// is a target, and ClipsPanel's cards can be dragged onto them or placed with the Add to report button (the way
// that needs no dragging, WCAG 2.2 SC 2.5.7). Built on @dnd-kit/core: mouse, touch and keyboard sensors, and the
// page scrolls near its edges while a clip is carried.
//
// Auto-scroll note: dnd-kit scrolls the scrollable ancestors of the carried card. A screen that puts the editor in
// its own scroll box must make that box an ancestor of the tray too, or let the page itself scroll.
import {
  DndContext,
  DragOverlay,
  KeyboardSensor,
  MeasuringStrategy,
  MouseSensor,
  TouchSensor,
  pointerWithin,
  rectIntersection,
  useSensor,
  useSensors,
  type Announcements,
  type CollisionDetection,
  type DragMoveEvent,
  type ScreenReaderInstructions,
} from "@dnd-kit/core";
import { useCallback, useContext, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { t } from "../i18n";
import { blocks, gapAtOffset, insertClip, paragraphsBefore } from "./clipText";
import {
  PlacingContext,
  type ClipPlacingApi,
  type DragInfo,
  type Hover,
  type PlacingInternals,
  type Point,
  type SectionRegistration,
} from "./clipPlacingContext";

export type { ClipPlacingApi, DragInfo } from "./clipPlacingContext";

/** The placing tools for the nearest ClipPlacingProvider. */
export function useClipPlacing(): ClipPlacingApi {
  const placing = useContext(PlacingContext);
  if (!placing) throw new Error("useClipPlacing needs a ClipPlacingProvider around it");
  return placing;
}

// The pointer decides when there is one; the keyboard has only the moved card to go by.
const collisions: CollisionDetection = (args) => {
  const hit = pointerWithin(args);
  return hit.length ? hit : rectIntersection(args);
};

function pointOf(e: DragMoveEvent): Point {
  const start = e.activatorEvent as Partial<MouseEvent & TouchEvent> | null;
  if (start && typeof start.clientX === "number" && typeof start.clientY === "number") {
    return { x: start.clientX + e.delta.x, y: start.clientY + e.delta.y };
  }
  const touch = start?.touches?.[0] ?? start?.changedTouches?.[0];
  if (touch) return { x: touch.clientX + e.delta.x, y: touch.clientY + e.delta.y };
  const r = e.active.rect.current.translated;
  return r ? { x: r.left + r.width / 2, y: r.top + r.height / 2 } : { x: 0, y: 0 };
}

export function ClipPlacingProvider({ children }: { children: ReactNode }) {
  const registry = useRef(new Map<string, SectionRegistration>());
  const lastFocused = useRef<string | null>(null);
  const lastPoint = useRef<Point>({ x: 0, y: 0 });
  const draggingRef = useRef<DragInfo | null>(null);
  const hoverRef = useRef<Hover | null>(null);
  const [message, setMessage] = useState({ n: 0, text: "" });
  const [dragging, setDragging] = useState<DragInfo | null>(null);
  const [hover, setHoverState] = useState<Hover | null>(null);
  const [placedKey, setPlacedKey] = useState("");

  const setHover = useCallback((next: Hover | null) => {
    hoverRef.current = next;
    setHoverState(next);
  }, []);

  const announce = useCallback((text: string) => setMessage((m) => ({ n: m.n + 1, text })), []);

  const touch = useCallback(() => {
    const ids = new Set<string>();
    registry.current.forEach((reg) => reg.getRefs().forEach((r) => ids.add(r.clip_id)));
    setPlacedKey([...ids].sort().join(","));
  }, []);

  const register = useCallback(
    (key: string, reg: SectionRegistration) => {
      registry.current.set(key, reg);
      touch();
      return () => {
        if (registry.current.get(key) === reg) registry.current.delete(key);
        if (lastFocused.current === key) lastFocused.current = null;
        touch();
      };
    },
    [touch],
  );

  const setLastFocused = useCallback((key: string) => {
    lastFocused.current = key;
  }, []);

  const put = useCallback(
    (clipId: string, key: string, gap: number, how: "after" | "end"): boolean => {
      const reg = registry.current.get(key);
      if (!reg || reg.readOnly) return false;
      const body = reg.getBody();
      const placed = insertClip(body, reg.getRefs(), clipId, gap);
      reg.onChange(placed.body, placed.refs);
      const n = paragraphsBefore(body, gap);
      const params = { n, section: reg.label ?? "" };
      const kind = how === "end" ? "at_end" : n > 0 ? "after_paragraph" : "at_start";
      announce(t(reg.label ? `clips.announce_${kind}_in` : `clips.announce_${kind}`, params));
      return true;
    },
    [announce],
  );

  const placeAt = useCallback((clipId: string, key: string, gap: number) => put(clipId, key, gap, "after"), [put]);

  const addToReport = useCallback(
    (clipId: string) => {
      // With one section on the screen there is nowhere else to go: no click in it is needed first.
      const only = registry.current.size === 1 ? [...registry.current.keys()][0]! : null;
      const key = lastFocused.current ?? only;
      const reg = key ? registry.current.get(key) : undefined;
      if (!key || !reg || reg.readOnly) {
        announce(t("clips.announce_need_focus"));
        return;
      }
      const caret = reg.getCaret();
      if (caret) put(clipId, key, gapAtOffset(reg.getBody(), caret.bodyOffset).gap, "after");
      else put(clipId, key, blocks(reg.getBody()).length, "end");
    },
    [announce, put],
  );

  const startDrag = useCallback(
    (drag: DragInfo) => {
      draggingRef.current = drag;
      setDragging(drag);
      setHover(null);
    },
    [setHover],
  );

  const hoverAt = useCallback(
    (key: string | null, point: Point) => {
      lastPoint.current = point;
      if (!key) {
        if (hoverRef.current) setHover(null);
        return;
      }
      // Until the section has switched to its drop view there are no gaps to measure; the effect below measures then.
      const gap = registry.current.get(key)?.gapAt(point) ?? null;
      const now = hoverRef.current;
      if (now && now.sectionKey === key && now.gap === gap) return;
      setHover({ sectionKey: key, gap });
    },
    [setHover],
  );

  const sectionOver = hover?.sectionKey ?? null;
  useLayoutEffect(() => {
    if (!sectionOver) return;
    const gap = registry.current.get(sectionOver)?.gapAt(lastPoint.current) ?? null;
    const now = hoverRef.current;
    if (now && now.sectionKey === sectionOver && now.gap !== gap) setHover({ sectionKey: sectionOver, gap });
  }, [sectionOver, setHover]);

  const endDrag = useCallback(
    (commit: boolean) => {
      const drag = draggingRef.current;
      const over = hoverRef.current;
      draggingRef.current = null;
      setDragging(null);
      setHover(null);
      if (commit && drag && over && over.gap !== null) put(drag.clipId, over.sectionKey, over.gap, "after");
    },
    [put, setHover],
  );

  const placedClipIds = useMemo<ReadonlySet<string>>(() => new Set(placedKey.split(",").filter(Boolean)), [placedKey]);

  const value = useMemo<PlacingInternals>(
    () => ({ addToReport, placeAt, startDrag, hoverAt, endDrag, announce, dragging, hover, placedClipIds, register, touch, setLastFocused }),
    [addToReport, placeAt, startDrag, hoverAt, endDrag, announce, dragging, hover, placedClipIds, register, touch, setLastFocused],
  );

  const sensors = useSensors(
    useSensor(MouseSensor, { activationConstraint: { distance: 6 } }),
    useSensor(TouchSensor, { activationConstraint: { delay: 200, tolerance: 8 } }),
    useSensor(KeyboardSensor),
  );

  const announcements: Announcements = {
    onDragStart: () => t("clips.dnd_picked_up"),
    onDragOver: ({ over }) => (over ? t("clips.dnd_over") : t("clips.dnd_over_nothing")),
    onDragEnd: ({ over }) => (over ? undefined : t("clips.dnd_dropped_nothing")),
    onDragCancel: () => t("clips.dnd_cancelled"),
  };
  const instructions: ScreenReaderInstructions = { draggable: t("clips.dnd_instructions") };

  return (
    <PlacingContext.Provider value={value}>
      <DndContext
        sensors={sensors}
        collisionDetection={collisions}
        measuring={{ droppable: { strategy: MeasuringStrategy.Always } }}
        autoScroll={{ threshold: { x: 0.1, y: 0.15 } }}
        accessibility={{ announcements, screenReaderInstructions: instructions }}
        onDragStart={(e) => {
          const data = e.active.data.current as DragInfo | undefined;
          if (data) startDrag(data);
        }}
        onDragMove={(e) => hoverAt((e.over?.data.current as { sectionKey?: string } | undefined)?.sectionKey ?? null, pointOf(e))}
        onDragEnd={(e) => endDrag(e.over !== null)}
        onDragCancel={() => endDrag(false)}
      >
        {children}
        <DragOverlay dropAnimation={null}>
          {dragging && (
            <div className="av-clip-overlay" data-testid="clip-drag-overlay">
              {dragging.src ? <img src={dragging.src} alt="" /> : <span>{dragging.name}</span>}
            </div>
          )}
        </DragOverlay>
      </DndContext>
      <p className="av-clips__live" role="status" aria-live="polite">
        <span key={message.n}>{message.text}</span>
      </p>
    </PlacingContext.Provider>
  );
}
