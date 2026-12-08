// Placing clips in report text (decision 0040). A body is one string; a clip is the marker `[[clip:n]]` alone on its
// own line, and the n-th entry of `clipRefs` says which clip it is. Numbers run 1..k in the order the markers first
// appear and each marker stands once (the same clip placed twice is two refs with the same clip_id), which is what
// the server checks (api/app/core/contracts/clips.py). These functions are pure, never touch `[[cite:n]]` markers and
// always hand back a body and refs that agree.

export interface ClipRef {
  clip_id: string;
  /** A short label the expert may add; at most 300 characters. */
  caption?: string;
}

export const CAPTION_MAX = 300;

export interface TextSegment {
  kind: "text";
  /** What the person sees and edits: without the line breaks that set a marker apart. */
  text: string;
  /** The line breaks between the marker before this text and the text itself. */
  lead: string;
  /** The line breaks between this text and the marker after it. */
  trail: string;
}
export interface ClipSegment {
  kind: "clip";
  /** The number in the marker. */
  n: number;
  /** The marker exactly as written. */
  raw: string;
}
export type Segment = TextSegment | ClipSegment;

export interface Placed {
  body: string;
  refs: ClipRef[];
}

const MARKER_SPLIT = /(\[\[clip:\d+\]\])/;
const MARKER_ANY = /\[\[clip:(\d+)\]\]/g;
const CLIP_LINE = /^[ \t]*(\[\[clip:\d+\]\])[ \t\r]*$/;
const LEADING_BREAKS = /^(?:\r?\n)*/;
const TRAILING_BREAKS = /(?:\r?\n)*$/;
const GAP = "\n\n";

/** The body as text, clip, text, clip, ..., text: always starting and ending with text (possibly empty). */
export function splitBody(body: string): Segment[] {
  const parts = body.split(MARKER_SPLIT);
  const last = parts.length - 1;
  return parts.map((part, i): Segment => {
    if (i % 2 === 1) return { kind: "clip", n: Number(/\d+/.exec(part)![0]), raw: part };
    const lead = i > 0 ? LEADING_BREAKS.exec(part)![0] : "";
    const rest = part.slice(lead.length);
    const trailMatch = i < last ? TRAILING_BREAKS.exec(rest)! : null;
    const trail = trailMatch ? trailMatch[0] : "";
    return { kind: "text", text: trailMatch ? rest.slice(0, trailMatch.index) : rest, lead, trail };
  });
}

/** The exact inverse of `splitBody`. */
export function joinBody(segments: readonly Segment[]): string {
  return segments.map((s) => (s.kind === "clip" ? s.raw : s.lead + s.text + s.trail)).join("");
}

/** Where the text of segment `index` starts in the joined body. */
export function segmentStart(segments: readonly Segment[], index: number): number {
  let pos = 0;
  for (let i = 0; i < index; i++) {
    const s = segments[i]!;
    pos += s.kind === "clip" ? s.raw.length : s.lead.length + s.text.length + s.trail.length;
  }
  const at = segments[index];
  return pos + (at?.kind === "text" ? at.lead.length : 0);
}

/** The body with the text of segment `index` replaced; a marker always stays alone on its line. */
export function editSegment(body: string, index: number, text: string): string {
  const segments = splitBody(body);
  const seg = segments[index];
  if (!seg || seg.kind !== "text") return body;
  const before = index > 0;
  const after = index < segments.length - 1;
  let { lead, trail } = seg;
  if (text === "") {
    lead = before && after ? lead || GAP : "";
    trail = "";
  } else {
    if (before && !lead) lead = GAP;
    if (after && !trail) trail = GAP;
  }
  segments[index] = { kind: "text", text, lead, trail };
  return joinBody(segments);
}

export type Block = { kind: "text"; start: number; end: number } | { kind: "clip"; start: number; end: number; n: number };

/** The paragraphs (separated by blank lines) and figures of a body, in order, with where each sits in the string. A
 * figure line stands alone even with no blank line around it. */
export function blocks(body: string): Block[] {
  const out: Block[] = [];
  let open: { start: number; end: number } | null = null;
  let pos = 0;
  const close = () => {
    if (open) out.push({ kind: "text", ...open });
    open = null;
  };
  for (const line of body.split("\n")) {
    const lineStart = pos;
    pos += line.length + 1;
    if (line.trim() === "") {
      close();
      continue;
    }
    const clip = CLIP_LINE.exec(line);
    if (clip) {
      close();
      const start = lineStart + line.indexOf(clip[1]!);
      out.push({ kind: "clip", start, end: start + clip[1]!.length, n: Number(/\d+/.exec(clip[1]!)![0]) });
      continue;
    }
    const end = lineStart + line.replace(/\s+$/, "").length;
    open = open ? { start: open.start, end } : { start: lineStart, end };
  }
  close();
  return out;
}

/** The paragraphs of a piece of text, blank-line separated. */
export function paragraphs(text: string): string[] {
  return blocks(text)
    .filter((b) => b.kind === "text")
    .map((b) => text.slice(b.start, b.end));
}

/** How many paragraphs lie before gap `gap` (gap i is the line before block i; the last gap is the end). */
export function paragraphsBefore(body: string, gap: number): number {
  return blocks(body)
    .slice(0, Math.max(0, gap))
    .filter((b) => b.kind === "text").length;
}

/** The gap after the block holding `offset` (or, between blocks, the gap before the next one). */
export function gapAtOffset(body: string, offset: number): { gap: number; paragraphs: number } {
  const bs = blocks(body);
  const i = bs.findIndex((b) => b.end >= offset);
  const gap = i < 0 ? bs.length : offset >= bs[i]!.start ? i + 1 : i;
  return { gap, paragraphs: paragraphsBefore(body, gap) };
}

/** Number the markers 1..k in the order they appear, each with its own ref. A marker with no ref is dropped, and
 * a ref no marker names is left out. */
function renumber(body: string, refs: readonly ClipRef[]): Placed {
  const out: ClipRef[] = [];
  const next = body.replace(MARKER_ANY, (_m, digits: string) => {
    const ref = refs[Number(digits) - 1];
    if (!ref) return "";
    out.push(ref);
    return `[[clip:${out.length}]]`;
  });
  return { body: next, refs: out };
}

/** Put clip `clipId` at gap `at` (0 is before the first block, the number of blocks is the end). */
export function insertClip(body: string, refs: readonly ClipRef[], clipId: string, at: number): Placed {
  const bs = blocks(body);
  const gap = Math.min(bs.length, Math.max(0, Math.trunc(at)));
  const marker = `[[clip:${refs.length + 1}]]`;
  let next: string;
  if (bs.length === 0) {
    next = marker;
  } else if (gap < bs.length) {
    const here = bs[gap]!.start;
    const between = gap > 0 ? body.slice(bs[gap - 1]!.end, here) : GAP;
    const breaks = (between.match(/\n/g) ?? []).length;
    next = body.slice(0, here) + (breaks < 2 ? "\n" : "") + marker + GAP + body.slice(here);
  } else {
    const end = bs[bs.length - 1]!.end;
    next = body.slice(0, end) + GAP + marker + body.slice(end);
  }
  return renumber(next, [...refs, { clip_id: clipId }]);
}

/** Move figure `n` up or down past one paragraph or figure. At the top or bottom nothing changes. */
export function moveClip(body: string, refs: readonly ClipRef[], n: number, direction: "up" | "down"): Placed {
  const bs = blocks(body);
  const from = bs.findIndex((b) => b.kind === "clip" && b.n === n);
  const to = from + (direction === "up" ? -1 : 1);
  if (from < 0 || to < 0 || to >= bs.length) return { body, refs: [...refs] };
  const content = bs.map((b) => body.slice(b.start, b.end));
  [content[from], content[to]] = [content[to]!, content[from]!];
  let next = body.slice(0, bs[0]!.start);
  bs.forEach((b, i) => {
    next += content[i]! + body.slice(b.end, bs[i + 1]?.start);
  });
  return renumber(next, refs);
}

/** Take figure `n` out of the text, with one of the blank gaps beside it. */
export function removeClip(body: string, refs: readonly ClipRef[], n: number): Placed {
  const bs = blocks(body);
  const at = bs.findIndex((b) => b.kind === "clip" && b.n === n);
  if (at < 0) return { body, refs: [...refs] };
  const b = bs[at]!;
  const [from, to] = at > 0 ? [bs[at - 1]!.end, b.end] : bs.length > 1 ? [b.start, bs[1]!.start] : [b.start, b.end];
  return renumber(body.slice(0, from) + body.slice(to), refs);
}

/** Set (or, when empty, clear) the caption of figure `n`; the text is not touched. */
export function setCaption(body: string, refs: readonly ClipRef[], n: number, caption: string): Placed {
  const next = refs.map((r, i): ClipRef => {
    if (i !== n - 1) return r;
    const text = caption.slice(0, CAPTION_MAX);
    return text ? { clip_id: r.clip_id, caption: text } : { clip_id: r.clip_id };
  });
  return { body, refs: next };
}

/** Is there a clip marker in this text (so a pasted one must be renumbered)? */
export function hasClipMarker(text: string): boolean {
  return /\[\[clip:\d+\]\]/.test(text);
}

/** Words typed or pasted by the person, without any clip marker: only `insertClip` makes a marker, so one that comes
 * in with typed words is taken out (the rest, line endings included, is left as it was). */
export function stripClipMarkers(text: string): string {
  return text.replace(MARKER_ANY, "");
}

/** Renumber a body and refs that may disagree (after a paste, say). */
export function tidy(body: string, refs: readonly ClipRef[]): Placed {
  return renumber(body, refs);
}
