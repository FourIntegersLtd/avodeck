// Test stand-ins for slice C's screens: typed API bodies built from the generated schema, so a contract
// change breaks these first. Imported by the setup tests only.
import packFixtures from "../../foundation/platform-client/pack-fixtures.json";
import { api, type Schemas } from "../../foundation/platform-client";
import { http, json, server, signedIn } from "../../test/api";
import { CASE_A, me, PERSON_ID, PERSONAL_ORG } from "../../test/fixtures";

export type PackRun = "launch" | "fixture";

/** The launch pack's own words (party, instructing party, clinician, declaration): none may show under the fixture packs. */
export function launchWords(): RegExp {
  const pack = packFixtures.launch.case_pack as unknown as Schemas["CasePack"];
  const v = pack.vocabulary as Record<string, unknown>;
  const words = [
    ...pack.party_roles.map((r) => r.label!),
    ...pack.instructing_party_types.map((r) => r.label!),
    String(v.clinician),
    String(v.clinicians),
    String(v.declaration_name),
    String(v.court_bundle),
  ];
  const escape = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return new RegExp(`\\b(${words.map(escape).join("|")})\\b`, "i");
}

export function casePack(run: PackRun): Schemas["CasePack"] {
  return packFixtures[run].case_pack as unknown as Schemas["CasePack"];
}

/** The label of the same-person number box: the pack's own name for the identifier, never written in a test. */
export function identifierLabel(run: PackRun): string {
  return `Their ${String(casePack(run).vocabulary.subject_identifier)}`;
}

export function jurisdiction(run: PackRun): Schemas["JurisdictionSummary"] {
  return packFixtures[run].jurisdiction as unknown as Schemas["JurisdictionSummary"];
}

export function combination(run: PackRun): Schemas["PackCombination"] {
  const j = jurisdiction(run);
  const versions = casePack(run).versions;
  const ref = (code: string, name: string) => ({ code, name, version: versions[code] ?? "1" });
  return run === "launch"
    ? {
        jurisdiction: ref(j.code, j.name),
        case_type: ref("clin-neg-breach", "Case type A"),
        specialty: ref("general-practice", "Specialty A"),
        expert_roles: ["breach"],
      }
    : {
        jurisdiction: ref(j.code, j.name),
        case_type: ref("zz-case", "Test case"),
        specialty: ref("zz-specialty", "Test specialty"),
        expert_roles: ["assessor"],
      };
}

export function caseItem(run: PackRun, over: Partial<Schemas["Case"]> = {}): Schemas["Case"] {
  const combo = combination(run);
  return {
    id: CASE_A,
    label: "Mrs A",
    organisation_id: PERSONAL_ORG,
    named_expert_id: PERSON_ID,
    ever_served: false,
    jurisdiction: combo.jurisdiction.code,
    case_type: combo.case_type.code,
    specialty: combo.specialty.code,
    expert_role: combo.expert_roles[0]!,
    party_role: "other_side",
    instructing_party_type: null,
    court_track: null,
    due_date: "2026-11-30",
    status: "open",
    on_hold: false,
    allowed_actions: [],
    period_start: "2024-02-01",
    period_end: "2024-08-31",
    subject_status: null,
    created_at: "2026-10-02T09:00:00Z",
    updated_at: "2026-10-02T09:00:00Z",
    ...over,
  };
}

/** Signed in, with one case open under the given pack run. */
export function inCase(run: PackRun, over: Partial<Schemas["Case"]> = {}) {
  signedIn({ me: me(), pack: casePack(run) });
  server.use(
    http.get("/v1/cases/:caseId", () => json(caseItem(run, over), 200)),
    http.get("/v1/jurisdictions/:code", () => json(jurisdiction(run))),
    http.get("/v1/cases/:caseId/subject", () =>
      json({ status: null, label: "person", representative: null, identity_recorded: true }),
    ),
    http.get("/v1/cases/:caseId/process", () => json({ job: null })),
    http.get("/v1/me/stats/balance", () => json({ counts: { other_side: 14, instructing_side: 9 }, months: 12 })),
    http.get("/v1/cases/:caseId/focus-choice", () => json(focusChoice())),
    http.get("/v1/cases/:caseId/focus/core-count", () => json(coreCount())),
  );
  // Everything off unless the test already said otherwise (a flags handler set before `inCase` stays).
  if (!server.listHandlers().some((h) => (h as { info?: { path?: unknown } }).info?.path === "/v1/feature-flags")) {
    server.use(http.get("/v1/feature-flags", () => json({ flags: {} })));
  }
}

/** Turn flags on for the signed-in person (call after `inCase`). Everything not named stays off. */
export function flagsOn(...keys: string[]): void {
  server.use(http.get("/v1/feature-flags", () => json({ flags: Object.fromEntries(keys.map((k) => [k, true])) })));
  // With the staff flag on the case's own choice is on too, unless a test says otherwise (`nowFocusChoice`).
  if (keys.includes("focus_filter")) nowFocusChoice({ available: true, case_choice: true, on: true });
}

/** What the server says about focused review for the case: the staff flag off, nothing chosen. */
export function focusChoice(over: Partial<Schemas["FocusChoice"]> = {}): Schemas["FocusChoice"] {
  return { available: false, case_choice: null, account_default: false, on: false, set_by: null, set_at: null, ...over };
}

export function nowFocusChoice(over: Partial<Schemas["FocusChoice"]>): void {
  server.use(http.get("/v1/cases/:caseId/focus-choice", () => json(focusChoice(over))));
}

export function focusTerm(over: Partial<Schemas["IssueTermOut"]> = {}): Schemas["IssueTermOut"] {
  return {
    id: "e1111111-1111-4111-8111-111111111111",
    term: "anaemia",
    origin: "pack",
    status: "suggested",
    topic_key: "t1",
    ticked: true,
    strength: "moderate",
    auto: false,
    enabled_by_expert: true,
    version: 1,
    ...over,
  };
}

export function focusIssue(over: Partial<Schemas["FocusIssueOut"]> = {}): Schemas["FocusIssueOut"] {
  return {
    id: "f1111111-1111-4111-8111-111111111111",
    number: 1,
    text_verbatim: "Whether the blood results of 19 February 2024 were acted on appropriately.",
    confirmed_text: null,
    origin: "letter",
    status: "suggested",
    version: 1,
    page: 2,
    terms: [focusTerm(), focusTerm({ id: "e2222222-2222-4222-8222-222222222222", term: "ferritin" }), focusTerm({ id: "e3333333-3333-4333-8333-333333333333", term: "haemorrhoids", ticked: false, status: "removed" })],
    topic_covered: true,
    ...over,
  };
}

/** What `GET /focus` says of what it shows, and of words we unticked. */
type Focus = Schemas["FocusOut"];

/** The issues step as the server works it out: the two cards, the confirmed version and whether suggesting words is on. */
export function focus(over: Partial<Focus> = {}): Focus {
  return { fingerprint: "a".repeat(64), unticked_for_you: 0, packs_updated: false, issues: [focusIssue()], version: null, reading: false, issues_to_find: false, letter_failed: false, ai_terms_available: false, pending_changes: false, index_date: null, period: { start: "2024-01-01", end: "2024-06-30" }, ...over };
}

/** How many entries the dates asked about mean must be read in full, and whether every entry has been found. */
export function coreCount(over: Partial<Schemas["CoreCountOut"]> = {}): Schemas["CoreCountOut"] {
  return { total: 3, period: 2, undated: 1, kind: 0, source: 0, pages_not_listed: 0, all_found: true, ...over };
}

export function nowFocus(over: Partial<Focus>): void {
  server.use(http.get("/v1/cases/:caseId/focus", () => json(focus(over))));
}

export function question(over: Partial<Schemas["QuestionOut"]> = {}): Schemas["QuestionOut"] {
  return {
    id: "a1111111-1111-4111-8111-111111111111",
    number: 1,
    short_title: "Blood results",
    text_verbatim: "Whether the blood results of 19 February 2024 were acted on appropriately.",
    confirmed_text: null,
    kind: "breach",
    outside_expertise: false,
    outside_expertise_source: null,
    answer_parts: null,
    para_ref: "4.1",
    status: "suggested",
    version: 1,
    source_word_ids: ["p2-w10"],
    same_as: null,
    removable: false,
    instruction_version_id: "b1111111-1111-4111-8111-111111111111",
    source: "letter",
    page: 2,
    ...over,
  };
}

export function assumption(over: Partial<Schemas["AssumptionOut"]> = {}): Schemas["AssumptionOut"] {
  return {
    id: "c1111111-1111-4111-8111-111111111111",
    number: 1,
    text_verbatim: "You should assume that Mrs A attended every appointment recorded.",
    confirmed_text: null,
    para_ref: "6",
    status: "suggested",
    version: 1,
    source_word_ids: ["p2-w90"],
    instruction_version_id: "b1111111-1111-4111-8111-111111111111",
    ...over,
  };
}

/** What the server works out from the set: the done count, the total and the cited paragraphs in order. */
export function questions(over: Partial<Schemas["Questions"]> = {}): Schemas["Questions"] {
  const qs = over.questions ?? [question()];
  const as = over.assumptions ?? [assumption()];
  const cited = [
    ...qs.map((q) => ({ id: q.id, kind: "question" as const, para_ref: q.para_ref, text_verbatim: q.text_verbatim, outside_expertise: q.outside_expertise })),
    ...as.map((a) => ({ id: a.id, kind: "assumption" as const, para_ref: a.para_ref, text_verbatim: a.text_verbatim, outside_expertise: false })),
  ].filter((i): i is typeof i & { para_ref: string } => Boolean(i.para_ref));
  cited.sort((a, b) => a.para_ref.localeCompare(b.para_ref, "en", { numeric: true }));
  return {
    questions: qs,
    assumptions: as,
    confirmed_count: [...qs, ...as].filter((i) => i.status === "confirmed").length,
    total: qs.length + as.length,
    letter: cited,
    locked: false,
    unread: false,
    reading: false,
    read_failed: false,
    reopened: false,
    rejected: 0,
    warnings: [],
    version_no: 1,
    instruction_version_id: "b1111111-1111-4111-8111-111111111111",
    ...over,
  };
}

export function note(topic: Schemas["NoteDraft"]["topic"], over: Partial<Schemas["NoteDraft"]> = {}): Schemas["NoteDraft"] {
  return {
    topic,
    subject_key: `setup.notes.${topic}.subject`,
    body_key: `setup.notes.${topic}.body`,
    items: [],
    joint: false,
    recipients: [{ id: "d1111111-1111-4111-8111-111111111111", name: "Ms Rees", firm: "Rees & Co", email: null, type_key: "lawyer" }],
    ...over,
  };
}

/** After a change is saved the screen asks again: the server's next answer carries the changed items. */
export function nowAsked(over: Partial<Schemas["Questions"]>): void {
  server.use(http.get("/v1/cases/:caseId/questions", () => json(questions(over))));
}

/** What the server says is still to do on the profile, worked out from the other mocked endpoints. */
export async function missingSteps(about: boolean): Promise<string[]> {
  const some = async (path: "/v1/me/roles" | "/v1/me/training") => ((await api.GET(path)).data ?? []).length > 0;
  const flags = [
    about,
    await some("/v1/me/roles"),
    await some("/v1/me/training"),
    (await api.GET("/v1/me/template")).response.ok,
    (await api.GET("/v1/me/signature/image", { parseAs: "blob" })).response.ok,
  ];
  return ["about", "roles", "training", "template", "signature"].filter((_, i) => !flags[i]);
}
