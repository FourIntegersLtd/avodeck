// A stateful stand-in for the API, for the clips end-to-end test (decision 0040). Unlike the other stubs it
// remembers what the browser saves: the clips cut on the reader, the opinion and the report sections. So a clip
// cut on one screen shows on the next, and a reload brings back what was placed. It is a stub, not the real
// API: the real routes are covered by api/tests/http/test_report_clips_end_to_end.py.
import type { Page, Route } from "@playwright/test";
import packFixtures from "../../src/foundation/platform-client/pack-fixtures.json" with { type: "json" };

export const CASE_A = "44444444-4444-4444-8444-444444444444";
export const PAGE_NO = 118;
export const Q = "a2222222-2222-4222-8222-222222222222";
const ORG = "22222222-2222-4222-8222-222222222222";
const PERSON = "11111111-1111-4111-8111-111111111111";
const VERSION = "b1111111-1111-4111-8111-111111111111";
const PAGE_ID = "91111111-1111-4111-8111-111111111111";
const FACT = "f1111111-1111-4111-8111-111111111111";
// A blank page, 1000 x 1400, and a clip picture (any picture will do).
/** The picture version the stub names on every full-size page picture: the read sends it back. */
const PAGE_VERSION = "00000000-0000-4000-8000-0000000000e1";
const PAGE_SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="1400" viewBox="0 0 1000 1400"><rect width="1000" height="1400" fill="#ffffff"/></svg>';
const CLIP_SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="900" height="300" viewBox="0 0 900 300"><rect width="900" height="300" fill="#e8f0fe"/><rect x="20" y="20" width="400" height="40" fill="#1a3c6e"/></svg>';

export const OPINION_BODY = "First paragraph of the opinion.\n\nSecond paragraph of the opinion.";
export const SECTION_BODY = "First paragraph of the section.\n\nSecond paragraph of the section.";

interface ClipRow {
  id: string;
  page_no: number;
  region: { x0: number; y0: number; x1: number; y1: number };
  rotation: number;
  label: string;
  width_px: number;
  height_px: number;
  sha256: string;
  created_by: string;
  created_at: string;
  removed_at: string | null;
}
type ClipRefIn = { clip_id: string; caption?: string | null };

/** What the stub holds and what it was asked, for the test to read. */
export interface World {
  clips: ClipRow[];
  opinion: { body: string; clip_refs: ClipRefIn[]; version: number };
  sections: Map<string, { body: string; clip_refs: ClipRefIn[]; version: number }>;
  /** Every request the browser made, method and path, in order. */
  asked: Array<{ method: string; path: string }>;
  /** Bodies of the saves. */
  clipPosts: unknown[];
  opinionPuts: Array<{ body: string; clip_refs?: ClipRefIn[] }>;
  sectionPuts: Array<{ key: string; body: string; clip_refs?: ClipRefIn[] }>;
  reads: number[];
  firstSection: string;
}

const json = (route: Route, body: unknown, status = 200, headers: Record<string, string> = {}) =>
  route.fulfill({ status, contentType: "application/json", headers, body: JSON.stringify(body) });
const pageId = (n: number) => `99999999-9999-4999-8999-${String(n).padStart(12, "0")}`;
const clipId = (n: number) => `c0000000-0000-4000-8000-${String(n).padStart(12, "0")}`;

export async function stubClipsApi(page: Page): Promise<World> {
  const pack = packFixtures.launch.case_pack as unknown as Record<string, unknown>;
  const sectionKeys = (pack.report_sections as Array<{ key: string }>).map((s) => s.key);
  const sourceType = (pack.source_types as Array<{ key: string }>)[0]!.key;
  const checklist = (pack.compliance_checklist as unknown as { items: Array<{ key: string; text?: string; text_key?: string }> }).items;
  const party = (pack.instructing_party_types as Array<{ key: string }>)[0]!.key;
  const world: World = {
    clips: [],
    opinion: { body: OPINION_BODY, clip_refs: [], version: 1 },
    sections: new Map(),
    asked: [],
    clipPosts: [],
    opinionPuts: [],
    sectionPuts: [],
    reads: [],
    firstSection: sectionKeys[0]!,
  };
  const version = { id: VERSION, version_no: 1, type: "report", display_name: "Draft 1", status: "draft", created_at: "2026-10-18T09:00:00Z", page_count: 31, citation_style: "page", template_fallback: false, title: "Breach of duty report: Mrs A" };
  const theCase = {
    id: CASE_A, organisation_id: ORG, named_expert_id: PERSON, jurisdiction: "gb-eaw", case_type: "clin-neg-breach", specialty: "general-practice", expert_role: "single",
    label: "Mrs A", party_role: "other_side", instructing_party_type: party, court_track: "multi", due_date: "2026-11-30", status: "open", on_hold: false,
    created_at: "2026-10-01T09:00:00Z", updated_at: "2026-10-01T09:00:00Z",
    allowed_actions: ["case.view_metadata", "case.view_content", "fact.verify", "page.read", "page.rotate", "report.write", "report.sign", "report.serve", "opinion.write", "clip.create"],
  };
  const header = { number: 2, short_title: "A question", kind: "breach", kind_label_key: "question_type.breach", para_ref: "4.2" };
  const opinionOut = () => ({
    id: "e1111111-1111-4111-8111-111111111111", question_id: Q, body: world.opinion.body, citation_refs: [], clip_refs: world.opinion.clip_refs, view: null, provisional: false,
    test_text: null, restored_from: null, version: world.opinion.version, updated_at: "2026-10-18T09:00:00Z", lint: [],
    checks: [{ type: "uncited_fact", passed: true }, { type: "loaded_language", passed: true }, { type: "outside_expertise", passed: true }], changed_citations: [], stale: false,
  });
  const sectionOut = (key: string) => {
    const s = world.sections.get(key);
    return s ? { key, body: s.body, citations: [], clip_refs: s.clip_refs, version: s.version } : null;
  };
  const clipOut = (row: ClipRow) => row;

  await page.route("**/v1/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    const method = request.method();
    world.asked.push({ method, path });
    const c = `/v1/cases/${CASE_A}`;

    if (path === "/v1/auth/session") return json(route, { aal: "aal2", mfa_enrolled: true, mfa_complete: true, step_up_until: null, minutes_until_timeout: 30 });
    if (path === "/v1/feature-flags") return json(route, { flags: {} });
    if (path === "/v1/me") {
      return json(route, {
        person: { id: PERSON, email: "j.morgan@example.test", full_name: "Dr Jane Morgan", locale: "en-GB", timezone: "Europe/London", home_region: "uk", created_at: "2026-01-05T09:00:00Z" },
        expert: null, mfa_enrolled: true, memberships: [{ organisation_id: ORG, name: "Jane Morgan", kind: "personal", role: "owner", started_at: "2026-01-05T09:00:00Z" }],
      });
    }
    if (path === "/v1/notifications") return json(route, { items: [], unread_count: 0, email_bounced: false });
    if (path === c) return json(route, theCase);
    if (path === `${c}/pack`) return json(route, pack);

    // The clips: the tray, the picture of each, and cutting one from a page.
    if (path === `${c}/clips` && method === "GET") {
      const all = url.searchParams.get("include_removed") === "true";
      return json(route, { clips: world.clips.filter((k) => all || k.removed_at === null).slice().reverse().map(clipOut) });
    }
    const image = path.match(new RegExp(`^${c}/clips/([^/]+)/image$`));
    if (image) return world.clips.some((k) => k.id === image[1]) ? route.fulfill({ status: 200, contentType: "image/svg+xml", body: CLIP_SVG }) : json(route, { error: { code: "not_found", message: "" } }, 404);
    const cut = path.match(new RegExp(`^${c}/pages/(\\d+)/clips$`));
    if (cut && method === "POST") {
      const body = request.postDataJSON() as { region: ClipRow["region"]; label?: string };
      world.clipPosts.push({ page: Number(cut[1]), body });
      const n = world.clips.length + 1;
      const row: ClipRow = {
        id: clipId(n), page_no: Number(cut[1]), region: body.region, rotation: 0, label: body.label ?? "", width_px: 900, height_px: 300,
        sha256: String(n).repeat(64).slice(0, 64), created_by: PERSON, created_at: new Date(Date.UTC(2026, 10, 17, 10, n)).toISOString(), removed_at: null,
      };
      world.clips.push(row);
      return json(route, row, 201);
    }

    // The reader.
    if (path === `${c}/progress`) return json(route, { read: 1104, total: 1231, seconds_left: 7620 });
    if (path === `${c}/pages/unreadable`) return json(route, { pages: [], done: 0, total: 0 });
    if (path === `${c}/pages` && method === "GET") {
      const from = Number(url.searchParams.get("cursor") ?? 0) + 1;
      const to = Math.min(1231, from + Number(url.searchParams.get("limit") ?? 100) - 1);
      const pages = [];
      for (let n = from; n <= to; n++) pages.push({ page_no: n, page_id: pageId(n), source_type: null, read: n < 118, in_period: null, unreadable: false, duplicate_of_page_no: null, turn: 0 });
      return json(route, { pages, next_cursor: to < 1231 ? to : null });
    }
    const one = path.match(new RegExp(`^${c}/pages/(\\d+)(/\\w+)?$`));
    if (one) {
      const n = Number(one[1]);
      const tail = one[2] ?? "";
      if (tail === "/image") return route.fulfill({ status: 200, contentType: "image/svg+xml", headers: { etag: `"${PAGE_VERSION}"` }, body: PAGE_SVG });
      if (tail === "/read") {
        world.reads.push(n);
        return json(route, { page_no: n, read: true, first_read_at: "2026-10-18T10:00:00Z", page_changed: false });
      }
      if (tail === "") {
        return json(route, {
          page_id: pageId(n), page_no: n, source_type: sourceType, read: false, in_period: true, unreadable: false, rotation: 0, turn: 0, relevance: null,
          needs_clearer_copy: false, superseded_by_page_no: null, duplicate_of_page_no: null, handwriting: null, has_transcription: false, first_read_at: null,
        });
      }
      return json(route, { error: { code: "blind_read", message: "" } }, 423);
    }

    // The opinion screen.
    if (path === `${c}/questions`) {
      return json(route, {
        questions: [{ id: Q, number: 2, text_verbatim: "Question 2 text.", confirmed_text: null, kind: null, outside_expertise: false, para_ref: "4.2", status: "confirmed", version: 1, source_word_ids: [], instruction_version_id: PAGE_ID }],
        assumptions: [], locked: true, reading: false, read_failed: false, reopened: false, rejected: 0, warnings: [], version_no: 1, instruction_version_id: PAGE_ID,
      });
    }
    if (path === `${c}/write-progress`) return json(route, { answered: 1, total: 1, questions: [{ question_id: Q, number: 2, short_title: "A question", points_done: true, has_opinion: true }] });
    if (path === `${c}/questions/${Q}/workspace`) {
      return json(route, {
        question_id: Q, unlinked: [], chips: [{ fact_id: FACT, page_id: PAGE_ID, page_no: 118, kind: "symptom", value: "Bleeding for 3 weeks", event_date: null, quote_verbatim: "bleeding" }],
        guidance_on: null, guidance: [], checks: opinionOut().checks, not_run: [], suggested: [], can_check: true,
        points: { sides: [{ code: "a", label: "Side one", count: 1 }, { code: "b", label: "Side two", count: 1 }], differ: 0 },
        views: [{ code: "v1", label: "View one" }, { code: "v2", label: "View two" }], legal_test: "The pack's test of what a reasonable practitioner would have done.",
        opinion: opinionOut(), question: header,
      });
    }
    if (path === `${c}/questions/${Q}/opinion` && method === "PUT") {
      const body = request.postDataJSON() as { body: string; clip_refs?: ClipRefIn[] };
      const expected = `"${world.opinion.version}"`;
      if (request.headers()["if-match"] !== expected) return json(route, { error: { code: "stale", message: "" }, saved: opinionOut() }, 409);
      world.opinionPuts.push(body);
      world.opinion = { body: body.body, clip_refs: body.clip_refs ?? [], version: world.opinion.version + 1 };
      return json(route, opinionOut(), 200, { etag: `"${world.opinion.version}"` });
    }
    if (path === `${c}/questions/${Q}/opinion/lint`) return json(route, { open_issues: [], checks: opinionOut().checks, not_run: [] });

    // The report screen.
    if (path === `${c}/report`) {
      return json(route, {
        court_track_label: "multi-track",
        checklist: { rule_ref: "ref", items: checklist.map((item) => ({ key: item.key, text: item.text ?? null, text_key: item.text_key ?? null, done: true })) },
        sections: sectionKeys.map((key) => ({ key, written: true, generated: false })),
        version, versions: [version],
      });
    }
    if (path === `${c}/report/settings`) return json(route, { addressed: [], citation_style: "page", job_id: null, version: 3 }, 200, { etag: '"3"' });
    if (path === `${c}/report/methodology`) return json(route, { pages_read: 1231, pages_total: 1231, tasks: [] });
    if (path === `${c}/report/paragraphs`) return json(route, { version_id: VERSION, paragraphs: [] });
    const section = path.match(new RegExp(`^${c}/report/sections/([^/]+)$`));
    if (section) {
      const key = section[1]!;
      if (method === "GET") {
        const found = sectionOut(key);
        return found ? json(route, found, 200, { etag: `"${found.version}"` }) : json(route, { error: { code: "not_found", message: "" } }, 404);
      }
      if (method === "PUT") {
        const body = request.postDataJSON() as { body: string; clip_refs?: ClipRefIn[] };
        const had = world.sections.get(key)?.version ?? 0;
        if (had > 0 && request.headers()["if-match"] !== `"${had}"`) return json(route, { error: { code: "stale", message: "" } }, 409);
        world.sectionPuts.push({ key, ...body });
        world.sections.set(key, { body: body.body, clip_refs: body.clip_refs ?? [], version: had + 1 });
        const out = sectionOut(key)!;
        return json(route, out, 200, { etag: `"${out.version}"` });
      }
    }
    return json(route, { error: { code: "not_found", message: "" } }, 404);
  });

  // The first section the report offers already has two paragraphs of the expert's own words.
  world.sections.set(world.firstSection, { body: SECTION_BODY, clip_refs: [], version: 1 });
  return world;
}
