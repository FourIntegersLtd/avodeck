// What a section of report text and the clip-placing provider tell each other (decision 0040). Screens use
// ClipPlacingProvider, ProseWithFigures and ClipsPanel; this file holds only the shared shapes.
import { createContext } from "react";
import type { ClipRef } from "./clipText";

/** What the screen knows about a clip. The screen builds these from the API's clip list. */
export interface ClipInfo {
  id: string;
  /** The page the clip was cut from (the number the expert sees). */
  pageNo: number;
  /** The name the expert gave it, if any. */
  label?: string | null;
}

/** Gives a picture the browser can show for a clip (a blob or object URL made from the API's image route). */
export type LoadClipImage = (clipId: string) => Promise<string>;

export interface Point {
  x: number;
  y: number;
}

/** The caret in a section: which text box (its position among the segments of the body), where in that box, and
 * where that is in the whole body string. */
export interface ProseCaret {
  segment: number;
  offset: number;
  bodyOffset: number;
}

/** What a mounted section lets the provider do. */
export interface SectionRegistration {
  label?: string;
  readOnly: boolean;
  getBody(): string;
  getRefs(): ClipRef[];
  onChange(body: string, refs: ClipRef[]): void;
  getCaret(): ProseCaret | null;
  /** The gap nearest the point while the section is showing its drop view; null if it is not. */
  gapAt(point: Point): number | null;
}

/** The clip being carried. */
export interface DragInfo {
  clipId: string;
  /** The picture to show under the pointer, if it has loaded. */
  src: string | null;
  name: string;
}

export interface Hover {
  sectionKey: string;
  /** The open gap in that section, once it is known. */
  gap: number | null;
}

export interface ClipPlacingApi {
  /** The click path: after the paragraph holding the caret in the last text box used, or at the end of the last
   * section used; with neither, asks the person to click in the report first. */
  addToReport(clipId: string): void;
  /** Puts the clip at a gap of a section (0 is before the first paragraph or figure). False if it cannot. */
  placeAt(clipId: string, sectionKey: string, gap: number): boolean;
  /** The three steps of a drag, called by the drag library and open for tests. */
  startDrag(drag: DragInfo): void;
  hoverAt(sectionKey: string | null, point: Point): void;
  endDrag(commit: boolean): void;
  /** Says something to screen readers (and shows it) in the status line. */
  announce(message: string): void;
  dragging: DragInfo | null;
  hover: Hover | null;
  /** Ids of the clips placed in any section on screen. */
  placedClipIds: ReadonlySet<string>;
}

export interface PlacingInternals extends ClipPlacingApi {
  register(sectionKey: string, registration: SectionRegistration): () => void;
  /** A section's refs may have changed. */
  touch(): void;
  setLastFocused(sectionKey: string): void;
}

export const PlacingContext = createContext<PlacingInternals | null>(null);
