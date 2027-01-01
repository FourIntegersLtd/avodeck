// Test stand-in for the reader API (MSW). It keeps the server's blind-read rule: facts answer 423 until
// the page's read is recorded. Imported by the reader tests only.
import { setSaveKeys } from "./viewer";
import { screen } from "@testing-library/react";
import { vi } from "vitest";
import type { UserEvent } from "@testing-library/user-event";
import { forgetPages } from "../../foundation/lib/pageImageCache";
import type { Schemas } from "../../foundation/platform-client";
import { apiError, http, HttpResponse, json, server, signedIn } from "../../test/api";
import { CASE_ID, fact, JPEG, pageDetail, pageId, pageWords, queuePage, theCase, type PageWord } from "./testData";

/** What a page's picture needs and jsdom lacks. Called before each test that opens a page. */
export function stubPagePictures() {
  forgetPages(); // a picture kept by an earlier test would hide the request this one asserts on
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      observe() {}
      disconnect() {}
      unobserve() {}
      takeRecords() {
        return [];
      }
    },
  );
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:page"), revokeObjectURL: vi.fn() }));
  Element.prototype.scrollIntoView = vi.fn();
}

/** The picture version the mock server names on every full-size page picture. */
export const PAGE_VERSION = "00000000-0000-4000-8000-0000000000e1";

export interface ReaderApi {
  /** Page-state actions sent (ADR 0050): the path after the case, and the body. */
  reviewPosts: Array<{ path: string; body: Record<string, unknown> }>;
  reviewRequests: number;
  /** What `GET /reading-state` answers now (a test may change it), and how often it was asked. */
  readingState: Schemas["ReadingState"] | undefined;
  readingRequests: number;
  sets: { page: number; facts: { id: string; version: number }[] }[];
  undos: { id: string; ifMatch: string | null }[];
  factRequests: number;
  wordRequests: number;
  reads: Array<{ page: number; body: { dwell_seconds: number } }>;
  verifies: Array<{ id: string; ifMatch: string | null; body: Record<string, unknown> }>;
  flags: Array<{ id: string; method: string }>;
  points: unknown[];
  puts: Array<{ page: number; body: Record<string, unknown> }>;
  patches: Array<{ page: number; body: Record<string, unknown> }>;
  rotations: Array<{ pageId: string; body: Record<string, unknown> }>;
  /** Every view turn saved (`PUT /pages/{n}/turn`), in order. */
  turns: Array<{ page: number; body: Record<string, unknown> }>;
  /** How many small pictures (the page strip's) were asked for. */
  smallImages: number;
  /** The page list requests, as their query strings. */
  listRequests: string[];
  copies: Array<{ pageId: string; body: Record<string, unknown> }>;
  replaces: Array<{ pageId: string; body: Record<string, unknown> }>;
  appends: Array<Record<string, unknown>>;
  moves: Array<{ id: string; ifMatch: string | null; body: Record<string, unknown> }>;
  facts: Schemas["FactOut"][];
  /** Every bundle search sent (`POST /search`), as its body. */
  searches: Array<Record<string, unknown>>;
  /** Every bookmark or note saved (`PUT /pages/{n}/my-note`), in order. */
  noteSaves: Array<{ page: number; body: Record<string, unknown> }>;
  /** Every request for another reading (`POST /pages/{n}/second-reading`), with its query string. */
  secondReadingAsks: Array<{ page: number; query: string }>;
  /** Every "I've read this" sent for an entry (`POST /entries/{id}/read`), in order. */
  entryReads: Array<{ id: string; body: { dwell_seconds: number } }>;
  /** Every request for the groups (`GET /entries`), as its query string. */
  entryLists: string[];
  read: boolean;
  /** Clips: every list request, and every clip made, renamed or removed. */
  clipLists: number;
  clipPosts: Array<{ page: number; body: { region: Record<string, number>; label?: string | null; turn?: number } }>;
  clipRenames: Array<{ id: string; label: string }>;
  clipRemoves: string[];
  verifyStatus?: number;
  verifyCode?: string;
  putStatus?: number;
  putCode?: string;
}

export interface ReaderOpts {
  /** What `GET /reading-state` answers (default: switched off). */
  readingState?: Schemas["ReadingState"];
  /** What `GET /pages/{n}/review` answers once the page is read. */
  review?: Partial<Schemas["PageReviewOut"]>;
  /** Every page-state action is refused with this status and code (default: they work). */
  reviewRefused?: { status: number; code: string };
  /** The page's words cannot be loaded. */
  wordsRefused?: boolean;
  page?: number;
  alreadyRead?: boolean;
  reassigned?: boolean;
  /** The page detail says read although the server holds no read record (to prove a 423 shows nothing). */
  pageSaysRead?: boolean;
  inPeriod?: boolean;
  /** The case's period of interest, as dates (default: none). */
  period?: { start: string; end: string };
  facts?: Schemas["FactOut"][];
  /** What the server says about the page's progress, when a test needs it to differ from the facts. */
  counts?: { done: number; total: number };
  queue?: Schemas["UnreadablePage"][];
  /** Pages that were read but hard to read (default none). */
  hardPages?: number[];
  /** What the bundle summary says gave no facts (default none). */
  noFacts?: { failed?: number[]; empty?: number[] };
  /** The page's words (default: `pageWords()`). */
  words?: PageWord[];
  /** The case's last page number (the page list answers no page after it). */
  lastPage?: number;
  /** The page's reading as one text (default: its words joined). */
  reading?: string;
  /** The page was replaced by a clearer copy: its number, whether the expert read it, and its words. */
  clearer?: { page: number; read: boolean; words: PageWord[] };
  /** What the progress endpoint says (default 3 of 10, 5 minutes left). */
  progress?: { read: number; total: number; seconds_left: number };
  /** How the page is turned for reading when it opens (default 0). */
  turn?: number;
  /** The bundle has pages 1 to `pageCount`, listed a block at a time (cursor and limit) as the server does. */
  pageCount?: number;
  /** Pages the list says were read (with `pageCount`). */
  readPages?: number[];
  /** What a bundle search finds: page number to its hits and boxes (default none). */
  searchHits?: Record<number, { hits: number; boxes: Array<{ x0: number; y0: number; x1: number; y1: number }> }>;
  /** The person's own bookmarks and notes when the screen opens (default none). */
  notes?: Array<{ page_no: number; bookmarked: boolean; note: string }>;
  /** The page's source type (default: the test page's own; null = never sorted). */
  sourceType?: string | null;
  /** The day the papers were received, as the page detail gives it (R2-09). */
  receivedDay?: string;
  /** Whether the server thinks a person must check this page by hand (default false). */
  needsCheck?: boolean;
  /** What another reading answers once asked for (default: queued). */
  secondReading?: Schemas["SecondReadingOut"];
  /** The feature flags this person has (default: none on). `"error"` makes the flags request fail. */
  flags?: Record<string, boolean> | "error";
  /** What the server says about focused review for the case (`GET /focus-choice`). Default: on when the staff flag
   * `focus_filter` is in `flags` (the case's own choice on), else off. */
  focusChoice?: Partial<Schemas["FocusChoice"]>;
  /** The words the expert chose, as the groups list them (default none). */
  terms?: Array<{ id: string; term: string }>;
  /** Holds the answer to "I've read this" for an entry until it is called (to test the screen while it waits). */
  holdEntryRead?: Promise<void>;
  /** Holds the full-size picture until it is called (to test the screen before the picture is shown). */
  holdImage?: Promise<void>;
  /** The questions the expert has confirmed (default two). */
  questions?: Array<{ id: string; number: number; short_title: string }>;
  /** Making a point is refused with this status and code (default: it works). */
  pointRefused?: { status: number; code: string };
  /** The case's clips when it opens (default none). */
  clips?: Array<Schemas["ClipOut"]>;
  /** The entry read is refused with this status and code (default: it works). */
  entryReadRefused?: { status: number; code: string };
}

export const QUESTION_1 = "00000000-0000-0000-0000-0000000000b1";
export const QUESTION_2 = "00000000-0000-0000-0000-0000000000b2";

/** The issues as `GET /focus` answers, with nothing waiting to be confirmed. */
export const focusNow = (over: Partial<Schemas["FocusOut"]> = {}): Schemas["FocusOut"] => ({
  fingerprint: "a".repeat(64), pending_changes: false, packs_updated: false, unticked_for_you: 0, index_date: null, period: null, issues: [], version: 1, reading: false, issues_to_find: false, letter_failed: false, ai_terms_available: false, ...over,
});

/** Mounts every reader endpoint for a case; returns what it saw. */
export function mockReader(pack: Schemas["CasePack"], opts: ReaderOpts = {}): ReaderApi {
  const pageNo = opts.page ?? 118;
  const api: ReaderApi = {
    reviewPosts: [],
    reviewRequests: 0,
    readingState: opts.readingState,
    readingRequests: 0,
    factRequests: 0,
    wordRequests: 0,
    reads: [],
    verifies: [],
    flags: [],
    points: [],
    puts: [],
    patches: [],
    rotations: [],
    turns: [],
    smallImages: 0,
    listRequests: [],
    copies: [],
    replaces: [],
    appends: [],
    moves: [],
    searches: [],
    noteSaves: [],
    secondReadingAsks: [],
    entryReads: [],
    entryLists: [],
    facts: opts.facts ?? [fact(1), fact(2)],
    undos: [],
    sets: [],
    read: opts.alreadyRead ?? false,
    clipLists: 0,
    clipPosts: [],
    clipRenames: [],
    clipRemoves: [],
  };
  let clips = [...(opts.clips ?? [])];
  const beforeRejection = new Map<string, Schemas["FactOut"]["status"]>();
  let turn = opts.turn ?? 0;
  let asked = false;
  const listed = (n: number) => ({ page_no: n, page_id: pageId(n), source_type: null, read: (opts.readPages ?? []).includes(n), in_period: null, unreadable: false, duplicate_of_page_no: null, turn: 0 });
  let notes = (opts.notes ?? []).map((n) => ({ ...n, updated_at: "2026-10-23T10:00:00Z" }));
  let queue = opts.queue ?? [queuePage(612), queuePage(640), queuePage(655)];
  const c = `/v1/cases/${CASE_ID}`;
  signedIn({ pack });
  server.use(
    http.get(`${c}/reading-state`, () => {
      api.readingRequests += 1;
      return json(api.readingState ?? { enabled: false, total: 0, processed: 0, pages_with_facts: 0, complete: true, pages: [], unsorted_pages: [] });
    }),
    http.get(`${c}/pages/:n/review`, () => {
      api.reviewRequests += 1;
      if (!api.read) return apiError(423, "blind_read");
      return json({ result_hash: "a".repeat(64), new_information: false, late_facts: [], items: [], regions: [], own_eyes: [], ...opts.review });
    }),
    ...["pages/:n/late-facts/acknowledge", "facts/:f/resolve", "pages/:n/regions/:r/disposition", "pages/:n/own-eyes"].map((path) =>
      http.post(`${c}/${path}`, async ({ request }) => {
        api.reviewPosts.push({ path: new URL(request.url).pathname.split(`${CASE_ID}/`)[1]!, body: (await request.json()) as Record<string, unknown> });
        if (opts.reviewRefused) return apiError(opts.reviewRefused.status, opts.reviewRefused.code);
        return json({});
      }),
    ),
    http.get("/v1/feature-flags", () => (opts.flags === "error" ? apiError(500, "internal") : json({ flags: opts.flags ?? {} }))),
    http.get(`${c}/focus-choice`, () => {
      const flagOn = typeof opts.flags === "object" && opts.flags.focus_filter === true;
      const base = { available: flagOn, case_choice: flagOn ? true : null, account_default: false, on: flagOn, set_by: null, set_at: null };
      return json({ ...base, ...opts.focusChoice });
    }),
    http.get(c, () => json(theCase())),
    http.post(`${c}/pages/:n/second-reading`, ({ params, request }) => {
      api.secondReadingAsks.push({ page: Number(params.n), query: new URL(request.url).search });
      asked = true;
      return json({ job_id: "00000000-0000-4000-8000-000000000009" }, 202);
    }),
    http.get(`${c}/pages/:n/second-reading`, () => json(asked ? (opts.secondReading ?? { status: "queued", reason: null, lines: [] }) : { status: "none", reason: null, lines: [] })),
    http.get(`${c}/pages/unreadable`, () => json({ pages: queue, done: queue.filter((p) => p.done).length, total: queue.length, hard_pages: opts.hardPages ?? [] })),
    http.get(`${c}/bundle/summary`, () => {
      const failed_pages = opts.noFacts?.failed ?? [];
      const empty_pages = opts.noFacts?.empty ?? [];
      const pages = [...failed_pages, ...empty_pages].sort((a, b) => a - b);
      return json({ no_facts: { count: pages.length, pages, failed_pages, empty_pages } });
    }),
    http.get(`${c}/pages`, ({ request }) => {
      const query = new URL(request.url).searchParams;
      api.listRequests.push(query.toString());
      if (opts.pageCount) {
        const from = Number(query.get("cursor") ?? 0) + 1;
        const limit = Number(query.get("limit") ?? 100);
        const to = Math.min(opts.pageCount, from + limit - 1);
        const pages = from <= to ? Array.from({ length: to - from + 1 }, (_, i) => listed(from + i)) : [];
        return json({ pages, next_cursor: to < opts.pageCount ? to : null });
      }
      const cursor = query.get("cursor");
      if (cursor !== null) {
        const next = Number(cursor) + 1;
        const pages = next <= (opts.lastPage ?? 100_000) ? [{ page_no: next, page_id: "x", source_type: null, read: false, in_period: null, unreadable: false, duplicate_of_page_no: null, turn: 0 }] : [];
        return json({ pages, next_cursor: null });
      }
      return json({ pages: [{ page_no: pageNo, page_id: "x", source_type: null, read: false, in_period: true, unreadable: false, duplicate_of_page_no: null, turn: 0 }], next_cursor: null });
    }),
    http.post(`${c}/search`, async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      api.searches.push(body);
      const found = Object.entries(opts.searchHits ?? {}).map(([n, v]) => ({ page_no: Number(n), hits: v.hits, boxes: v.boxes }));
      return json({ pages: found, total_hits: found.reduce((t, p) => t + p.hits, 0) });
    }),
    http.get(`${c}/my-notes`, () => json({ notes: [...notes].sort((a, b) => a.page_no - b.page_no) })),
    http.put(`${c}/pages/:n/my-note`, async ({ params, request }) => {
      const body = (await request.json()) as { bookmarked: boolean; note: string };
      const n = Number(params.n);
      api.noteSaves.push({ page: n, body });
      const kept = { page_no: n, bookmarked: body.bookmarked, note: body.note.trim(), updated_at: "2026-10-24T10:00:00Z" };
      notes = notes.filter((x) => x.page_no !== n);
      if (kept.bookmarked || kept.note) notes.push(kept);
      return json(kept);
    }),
    http.get(`${c}/progress`, () => json(opts.progress ?? { read: 3, total: 10, seconds_left: 300 })),
    http.get(`${c}/pages/:n/image`, async ({ request }) => {
      if (new URL(request.url).searchParams.get("size") === "small") api.smallImages += 1;
      else await opts.holdImage;
      return new HttpResponse(JPEG, { headers: { "Content-Type": "image/jpeg", ETag: `"${PAGE_VERSION}"` } });
    }),
    http.put(`${c}/pages/:n/turn`, async ({ params, request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      api.turns.push({ page: Number(params.n), body });
      turn = Number(body.degrees);
      return json(pageDetail(Number(params.n), { read: api.read, turn }));
    }),
    http.get(`${c}/pages/:n/facts`, () => {
      api.factRequests += 1;
      if (!api.read) return apiError(423, "blind_read");
      // The server works these out (done: dealt with; highlights: every fact not marked not right).
      const dealt = (f: Schemas["FactOut"]) => f.status === "rejected" || ((f.status === "verified" || f.status === "edited") && !f.needs_recheck);
      return json({
        facts: api.facts,
        total: opts.counts?.total ?? api.facts.length,
        done: opts.counts?.done ?? api.facts.filter(dealt).length,
        highlights: api.facts.filter((f) => f.status !== "rejected").map((f) => ({ id: f.id, word_ids: f.word_ids, bbox: f.bbox })),
        reassigned: opts.reassigned ?? false,
        needs_check: opts.needsCheck ?? false,
      });
    }),
    http.get(`${c}/pages/:n/words`, ({ params }) => {
      api.wordRequests += 1;
      if (opts.wordsRefused) return apiError(500, "internal");
      const clearer = opts.clearer && Number(params.n) === opts.clearer.page ? opts.clearer : null;
      if (clearer) return clearer.read ? json({ words: clearer.words, reading: clearer.words.map((x) => x.text).join(" ") }) : apiError(423, "blind_read");
      const words = opts.words ?? pageWords();
      return api.read ? json({ words, reading: opts.reading ?? words.map((x) => x.text).join(" ") }) : apiError(423, "blind_read");
    }),
    http.post(`${c}/facts/:id/move`, async ({ params, request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      api.moves.push({ id: String(params.id), ifMatch: request.headers.get("If-Match"), body });
      if (api.verifyStatus) return apiError(api.verifyStatus, api.verifyCode ?? "stale");
      const current = api.facts.find((f) => f.id === params.id)!;
      const next = { ...current, version: current.version + 1, word_ids: body.word_ids as string[] };
      api.facts = api.facts.filter((f) => f.id !== next.id);
      return json(next, 200);
    }),
    http.post(`${c}/pages/:n/read`, async ({ params, request }) => {
      api.reads.push({ page: Number(params.n), body: (await request.json()) as { dwell_seconds: number } });
      api.read = true;
      return json({ page_no: Number(params.n), read: true, first_read_at: "2026-10-18T10:00:00Z" });
    }),
    http.get(`${c}/entries`, ({ request }) => {
      api.entryLists.push(new URL(request.url).searchParams.toString());
      const counts = { match: 0, possible: 0, always: 0, unreadable: 0, none: 0, unsorted: 0 };
      return json({ status: "ready", focus_version: 1, counts, terms: opts.terms ?? [], entries: [], next_cursor: null });
    }),
    http.get(`${c}/focus`, () => json(focusNow())),
    http.get(`${c}/focus/searches`, () => json({ focus_version: null, searches: [] })),
    http.post(`${c}/entries/:id/read`, async ({ params, request }) => {
      api.entryReads.push({ id: String(params.id), body: (await request.json()) as { dwell_seconds: number } });
      await opts.holdEntryRead;
      if (opts.entryReadRefused) return apiError(opts.entryReadRefused.status, opts.entryReadRefused.code);
      api.read = true;
      return json({ entry_id: params.id, pages_read: [pageNo], read: true });
    }),
    http.post(`${c}/facts/:id/verify`, async ({ params, request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      api.verifies.push({ id: String(params.id), ifMatch: request.headers.get("If-Match"), body });
      if (api.verifyStatus) return apiError(api.verifyStatus, api.verifyCode ?? "stale");
      const current = api.facts.find((f) => f.id === params.id)!;
      const status = body.action === "correct" ? "verified" : body.action === "not_right" ? "rejected" : "edited";
      if (status === "rejected") beforeRejection.set(current.id, current.status);
      const next = {
        ...current,
        status: body.action === "correct" && current.needs_recheck ? current.status : status,
        needs_recheck: false,
        can_undo_not_right: status === "rejected",
        version: current.version + 1,
        value: body.action === "edit" && body.new_value != null ? String(body.new_value) : current.value,
        fields: body.action === "edit" && body.fields != null ? { ...current.fields, ...(body.fields as Record<string, unknown>) } : current.fields,
      };
      api.facts = api.facts.map((f) => (f.id === next.id ? next : f));
      return json(next, 200);
    }),
    http.post(`${c}/facts/:id/undo`, ({ params, request }) => {
      api.undos.push({ id: String(params.id), ifMatch: request.headers.get("If-Match") });
      if (api.verifyStatus) return apiError(api.verifyStatus, api.verifyCode ?? "stale");
      const current = api.facts.find((f) => f.id === params.id)!;
      // As the server does it: back to what it was before "Not right", else to a suggestion.
      const status = current.status === "rejected" ? (beforeRejection.get(current.id) ?? "suggested") : ("suggested" as const);
      const next = { ...current, status, version: current.version + 1 };
      api.facts = api.facts.map((f) => (f.id === next.id ? next : f));
      return json(next, 200);
    }),
    http.post(`${c}/pages/:n/facts/check`, async ({ params, request }) => {
      const body = (await request.json()) as { facts: { id: string; version: number }[] };
      api.sets.push({ page: Number(params.n), facts: body.facts });
      if (api.verifyStatus) return apiError(api.verifyStatus, api.verifyCode ?? "stale");
      const ids = new Set(body.facts.map((f) => f.id));
      api.facts = api.facts.map((f) => (ids.has(f.id) ? { ...f, status: "verified" as const, version: f.version + 1 } : f));
      return json({ facts: api.facts.filter((f) => ids.has(f.id)) }, 200);
    }),
    http.get(`${c}/questions`, ({ request }) => {
      const all = opts.questions ?? [{ id: QUESTION_1, number: 1, short_title: "First question" }, { id: QUESTION_2, number: 2, short_title: "Second question" }];
      return json({ questions: new URL(request.url).searchParams.get("answerable") === "true" ? all : [], assumptions: [] });
    }),
    http.post(`${c}/points/from-fact`, async ({ request }) => {
      api.points.push(await request.json());
      if (opts.pointRefused) return apiError(opts.pointRefused.status, opts.pointRefused.code);
      return json({ id: QUESTION_1 }, 201);
    }),
    http.post(`${c}/facts/:id/flag-point`, ({ params }) => {
      api.flags.push({ id: String(params.id), method: "POST" });
      api.facts = api.facts.map((f) => (f.id === params.id ? { ...f, flagged: true } : f));
      return json({ fact_id: params.id, flagged: true });
    }),
    http.delete(`${c}/facts/:id/flag-point`, ({ params }) => {
      api.flags.push({ id: String(params.id), method: "DELETE" });
      api.facts = api.facts.map((f) => (f.id === params.id ? { ...f, flagged: false } : f));
      return json({ fact_id: params.id, flagged: false });
    }),
    http.get(`${c}/pages/:n`, ({ params }) =>
      json(pageDetail(Number(params.n), { ...(opts.sourceType !== undefined ? { source_type: opts.sourceType } : {}), read: api.read || Boolean(opts.pageSaysRead), in_period: opts.inPeriod ?? true, period_start: opts.period?.start ?? null, period_end: opts.period?.end ?? null, first_read_at: api.read ? "2026-10-18T10:00:00Z" : null, superseded_by_page_no: opts.clearer && Number(params.n) === pageNo ? opts.clearer.page : null, turn: Number(params.n) === pageNo ? turn : 0, ...(opts.receivedDay ? { received_day: opts.receivedDay } : {}) })),
    ),
    http.put(`${c}/pages/:n/transcription`, async ({ params, request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      api.puts.push({ page: Number(params.n), body });
      if (api.putStatus) return apiError(api.putStatus, api.putCode ?? "unavailable");
      queue = queue.map((p) => (p.page_no === Number(params.n) ? { ...p, done: true, has_transcription: true } : p));
      return json({ job_id: "77777777-7777-4777-8777-777777777777" }, 202);
    }),
    http.patch(`${c}/pages/:n`, async ({ params, request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      api.patches.push({ page: Number(params.n), body });
      queue = queue.map((p) =>
        p.page_no === Number(params.n)
          ? { ...p, needs_clearer_copy: Boolean(body.needs_clearer_copy) || p.needs_clearer_copy, done: true }
          : p,
      );
      return json(pageDetail(Number(params.n), { needs_clearer_copy: true }));
    }),
    http.post(`${c}/pages/:id/rotate`, async ({ params, request }) => {
      api.rotations.push({ pageId: String(params.id), body: (await request.json()) as Record<string, unknown> });
      return json({ job_id: "77777777-7777-4777-8777-777777777777" }, 202);
    }),
    http.put(`${c}/pages/:id/duplicate`, async ({ params, request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      api.copies.push({ pageId: String(params.id), body });
      queue = queue.map((p) => (p.page_id === params.id ? { ...p, is_copy: true, done: true } : p));
      return json({ page_id: params.id, page_no: 0, copy_of_page_id: null, copy_of_page_no: body.copy_of_page_no, status: "confirmed", version: 1 });
    }),
    http.post(`${c}/documents/append`, async ({ request }) => {
      api.appends.push((await request.json()) as Record<string, unknown>);
      return json({ job_id: "77777777-7777-4777-8777-777777777777", bundle_version: 2 }, 202);
    }),
    http.post(`${c}/pages/:id/replace`, async ({ params, request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      api.replaces.push({ pageId: String(params.id), body });
      queue = queue.map((p) => (p.page_id === params.id ? { ...p, has_clearer_copy: true, done: true } : p));
      return json({ page_id: params.id, document_id: body.document_id, new_page_id: null, new_page_no: null });
    }),
    http.get(`${c}/clips`, () => {
      api.clipLists += 1;
      return json({ clips: clips.filter((x) => !x.removed_at) });
    }),
    http.post(`${c}/pages/:n/clips`, async ({ params, request }) => {
      const body = (await request.json()) as { region: Schemas["Region"]; label?: string | null; turn?: number };
      api.clipPosts.push({ page: Number(params.n), body });
      const made = { id: `c0000000-0000-4000-8000-00000000000${clips.length + 1}`, page_no: Number(params.n), region: body.region, rotation: (body.turn ?? turn) as 0 | 90 | 180 | 270, label: body.label ?? "", width_px: 900, height_px: 400, sha256: "a".repeat(64), created_by: "p", created_at: "2026-11-17T10:00:00Z", removed_at: null };
      clips = [made, ...clips];
      return json(made, 201);
    }),
    http.get(`${c}/clips/:id/image`, () => new HttpResponse(JPEG, { headers: { "content-type": "image/jpeg" } })),
    http.patch(`${c}/clips/:id`, async ({ params, request }) => {
      const body = (await request.json()) as { label: string };
      api.clipRenames.push({ id: String(params.id), label: body.label });
      clips = clips.map((x) => (x.id === params.id ? { ...x, label: body.label } : x));
      return json(clips.find((x) => x.id === params.id));
    }),
    http.delete(`${c}/clips/:id`, ({ params }) => {
      api.clipRemoves.push(String(params.id));
      clips = clips.map((x) => (x.id === params.id ? { ...x, removed_at: "2026-11-17T11:00:00Z" } : x));
      return new HttpResponse(null, { status: 204 });
    }),
  );
  return api;
}

/** jsdom has no PointerEvent: a mouse event that also carries a pointer id, so drags carry their positions. */
export function withPointerEvents(): void {
  if (typeof PointerEvent !== "undefined") return;
  class Pointer extends MouseEvent {
    pointerId: number;
    constructor(type: string, init: MouseEventInit & { pointerId?: number } = {}) {
      super(type, init);
      this.pointerId = init.pointerId ?? 0;
    }
  }
  vi.stubGlobal("PointerEvent", Pointer);
}

/** The "More tools" panel of the page toolbar, opened if it is closed (it closes once a tool is picked). */
export async function moreTools(user: UserEvent): Promise<HTMLElement> {
  const open = screen.queryByRole("menu", { name: "More" });
  if (open) return open;
  await user.click(await screen.findByRole("button", { name: "More" }));
  return screen.getByRole("menu", { name: "More" });
}

/** Opens "Find" on the page toolbar, if it is not open already. */
export async function openFind(user: UserEvent): Promise<void> {
  await screen.findByRole("toolbar", { name: "Page view" });
  if (!screen.queryByRole("searchbox", { name: "Find words in the bundle" })) await user.click(screen.getByRole("button", { name: "Find" }));
}

/** The single keys that save are off until switched on in Keyboard shortcuts (U-054). */
export function keysOn(): void {
  setSaveKeys(true);
}

/** Opens one of the panel's three tabs beside the page. */
export async function openTab(user: UserEvent, name: "On this page" | "My notes" | "My clips"): Promise<void> {
  await user.click(await screen.findByRole("button", { name }));
}
