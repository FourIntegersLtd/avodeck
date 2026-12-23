// @vitest-environment node
// Every key the code asks for exists in the base language file, and no value is empty.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "vitest";
import { hasMessage, registerMessages } from "../i18n";
import { files, isTest, WEB } from "./walk";

const BASE = join(WEB, "src/foundation/i18n/en-GB.json");
const KEY_CALL = /\bt\(\s*["'`]([a-z][a-z0-9_]*(?:\.[a-z0-9_]+)+)["'`]/g;

test("en-GB.json is a flat map of dotted keys to non-empty strings", () => {
  const messages = JSON.parse(readFileSync(BASE, "utf8")) as Record<string, unknown>;
  expect(Object.keys(messages).length).toBeGreaterThan(20);
  for (const [key, value] of Object.entries(messages)) {
    expect(key).toMatch(/^[a-z][a-z0-9_]*(\.[a-z0-9_]+)+$/);
    expect(typeof value === "string" && value.trim().length > 0, key).toBe(true);
  }
});

test("every key used in the code exists (or has plural forms)", () => {
  const messages = JSON.parse(readFileSync(BASE, "utf8")) as Record<string, string>;
  const src = files(join(WEB, "src"), (rel) => /\.(ts|tsx)$/.test(rel) && !isTest(rel) && !rel.startsWith("src/foundation/guards/"));
  const missing: string[] = [];
  for (const path of src) {
    for (const [, key] of readFileSync(path, "utf8").matchAll(KEY_CALL)) {
      if (!(key! in messages) && !(`${key}_one` in messages && `${key}_other` in messages)) missing.push(`${path.slice(WEB.length + 1)}: ${key}`);
    }
  }
  expect(missing).toEqual([]);
});

// Keys built from a value, like t(`upload.phase.${phase}`): each template in the foundation's own screens is
// listed here with every value it can take, so a raw or tidied-up key can never reach the screen.
const TEMPLATE_CALL = /\bt\(\s*`([a-z][a-z0-9_.]*\$\{[^`]*)`/g;
const FOUNDATION = /^src\/(foundation|app|capabilities\/(account|today))\//;

/** The step and screen keys of every pack layer that has a workflow. */
function workflowKeys(kind: "key" | "screens"): string[] {
  const packs = join(WEB, "../packs");
  const yaml = files(packs, (rel) => rel.endsWith("workflow.yaml")).map((p) => readFileSync(p, "utf8"));
  const found = yaml.flatMap((text) =>
    kind === "key"
      ? [...text.matchAll(/^\s*- key: ([a-z_]+)/gm)].map((m) => m[1]!)
      : [...text.matchAll(/screens: \[([^\]]*)\]/g)].flatMap((m) => m[1]!.split(",").map((x) => x.trim())),
  );
  return [...new Set(found)];
}

const TEMPLATES: Record<string, () => readonly string[]> = {
  "account.orgs.role.${m.role}": () => ["owner", "admin", "expert", "assistant", "viewer"],
  "app.nav.${key}": () => ["today", "cases", "profile", "help", "support"],
  "cases.empty.${c.key}.title": () => ["papers", "safe", "team"],
  "cases.empty.${c.key}.body": () => ["papers", "safe", "team"],
  "help.form.topic.${value}": () => ["case", "account", "billing", "other"],
  // A step a pack adds may have no walk-through words; the screen passes an empty fallback.
  "today.how.step.${key}.body": () => [],
  "today.first.${item.key}.title": () => ["account", "profile", "signature"],
  "today.first.${item.key}.body": () => ["account", "profile", "signature"],
  "today.first.${item.key}.action": () => ["profile", "signature"],
  "today.first.hand.${k}.title": () => ["letter", "records", "date"],
  "today.first.hand.${k}.body": () => ["letter", "records", "date"],
  "steps.${key}": () => workflowKeys("key"),
  // "expert_meeting" is the pack's own word (CaseHeader's screenWords).
  "screens.${key}": () => workflowKeys("screens").filter((k) => k !== "expert_meeting"),
  "ui.status.${status}": () => ["checked", "please_check", "not_right", "look"],
  "ui.status.${mark}": () => ["checked", "please_check", "not_right", "look"],
  "ui.status.${statusOf(current.status)}": () => [],
  "ui.status_row.${status}": () => ["ok", "warn", "stop"],
  "upload.phase.${phase}": () => ["hashing", "uploading", "retrying", "resuming", "finalizing", "done", "failed"],
};

test("every key built from a value in the foundation's screens is listed, and every value has its words", () => {
  const messages = JSON.parse(readFileSync(BASE, "utf8")) as Record<string, string>;
  const src = files(join(WEB, "src"), (rel) => FOUNDATION.test(rel) && /\.(ts|tsx)$/.test(rel) && !isTest(rel) && !rel.startsWith("src/foundation/guards/"));
  const used = new Set(src.flatMap((p) => [...readFileSync(p, "utf8").matchAll(TEMPLATE_CALL)].map((m) => m[1]!)));
  expect([...used].filter((template) => !(template in TEMPLATES)), "add these to TEMPLATES with their values").toEqual([]);
  const missing = [...used].flatMap((template) =>
    TEMPLATES[template]!()
      .map((value) => template.replace(/\$\{[^}]*\}/, value))
      .filter((key) => !(key in messages)),
  );
  expect(missing).toEqual([]);
});

// The slices' screens build keys too. Reader, pipeline and understand are not listed here yet.
const SLICES = ["after-serving", "close", "organisations", "report", "setup", "trial", "write"];
const SLICE_CALL = /\b([tw])\(\s*`([a-z][a-z0-9_.]*\$\{(?:[^`$]|\$\{[^}]*\})*)`/g;
const CASE_STATUSES = ["draft", "processing", "active", "served", "settled", "archived", "withdrawn", "deleted"];
const JOB_STATUSES = ["queued", "running", "done", "failed", "paused"];
const ROLES = ["owner", "admin", "expert", "assistant", "viewer"];

/** The core check names, as the server lists them. */
function coreChecks(): string[] {
  const text = readFileSync(join(WEB, "../api/app/features/report/checks.py"), "utf8");
  const from = text.indexOf('"report_built",');
  const listed = [...text.slice(from, text.indexOf(")", from)).matchAll(/"([a-z_]+)"/g)].map((m) => m[1]!);
  return [...listed, "clips_resolve", "clips_read"];
}

// Keyed by the whole key, with `*` for each built part. An empty list means the screen has its own fallback.
const SLICE_TEMPLATES: Record<string, () => readonly string[]> = {
  "after_serving.served.meeting_*": () => ["draft", "out_for_signature", "signed", "signed_external"],
  "after_serving.deadlines.reason.*": () => ["court_order", "agreement", "correction"],
  "after_serving.hearings.type.*": () => ["trial", "case_management", "other"],
  "after_serving.hearings.status.*": () => ["scheduled", "heard", "vacated", "adjourned"],
  "after_serving.change.kind.*": () => ["correction", "change_of_opinion"],
  "after_serving.change.kind.*_hint": () => ["correction", "change_of_opinion"],
  "close.intro.*": () => ["draft", "processing"],
  "close.wait.*": () => ["draft", "processing"],
  "close.status.*": () => CASE_STATUSES,
  "close.copies.*": () => ["reports", "method", "reads", "invoice"],
  "close.hold.reason.*": () => ["appeal", "related_claim", "complaint", "other"],
  "organisations.role.*": () => ROLES,
  "organisations.role_a.*": () => ROLES,
  "organisations.role_does.*": () => ROLES,
  "organisations.support.card.reason.*": () => ["help", "fault", "records"],
  "organisations.console.status.*": () => CASE_STATUSES.filter((s) => s !== "withdrawn"),
  "organisations.console.org.invite_state.*": () => ["pending", "accepted", "cancelled", "expired"],
  "organisations.console.case.job_status.*": () => JOB_STATUSES,
  "organisations.console.case.questions.state.*": () => ["none", "to_check", "confirmed"],
  "organisations.console.case.questions.read.*": () => ["not_needed", "reading", "read", "failed"],
  "organisations.console.case.report.check.*": () => ["not_run", "passed", "failed"],
  "organisations.console.case.offline.state.*": () => ["built", "downloaded", "revoked"],
  "report.colleague.*": () => ["bad_code", "locked", "expired", "unknown", "invalid"],
  "report.check.name.*": coreChecks,
  "report.check.explain.*": coreChecks,
  "report.check.explain.*.*": () => [], // a code with no words of its own falls back to the check's
  "report.check.unit.*": () => ["fact", "quote", "page", "question", "guideline", "figure"],
  "report.check.warning.*": () => ["uncited_fact", "loaded_language", "outside_expertise"],
  "report.report.style.*": () => [],
  "report.report.section.clip_markers.*": () => ["not_alone", "unknown_marker", "unused_ref", "numbering"],
  "report.sign.via.*": () => ["email", "post", "portal", "hand", "other"],
  "report.invoice.payment_*": () => ["paid", "part_paid", "written_off"],
  "report.invoice.field.*": () => ["hours", "fee"],
  "report.invoice.bank_*": () => ["account_name", "sort_code", "account_number", "iban", "bic"],
  "setup.conflicts.coverage.*": () => ["yes", "partial", "no", "unknown"],
  "setup.questions.*_number": () => ["question", "assumption"],
  "setup.profile.step.*": () => ["about", "roles", "training", "template", "signature"],
  "setup.section.*": () => [], // a pack's section falls back to its own name
  "setup.court_track.*": () => [], // the same, for a pack's court track
  "trial.pack.section.*": () => ["report", "chronology", "readiness", "joint_statement", "written_answers", "legal_tests"],
  "trial.pack.section.*_hint": () => ["report", "chronology", "readiness", "joint_statement", "written_answers", "legal_tests"],
  "trial.pack.stale_reason.*": () => ["hearing_adjourned", "hearing_changed", "new_pages", "new_served_version"],
  "kinds.*": () => [], // a pack's fact kind falls back to its own name
  "organisations.console.case.report.status.*": () => ["draft", "locked", "served", "withdrawn"],
  "write.points.verdict.*": () => ["supports", "contradicts", "not_addressed"],
};

test("every key built from a value in the slices' screens is listed, and every value has its words", async () => {
  registerMessages(JSON.parse(readFileSync(BASE, "utf8")) as Record<string, string>);
  const words = import.meta.glob("../../capabilities/{after-serving,close,organisations,report,setup,trial,write}/**/*words.ts");
  await Promise.all(Object.values(words).map((load) => load()));
  const used = new Set<string>();
  for (const slice of SLICES) {
    const src = files(join(WEB, "src/capabilities", slice), (rel) => /\.(ts|tsx)$/.test(rel) && !isTest(rel) && !rel.endsWith("words.ts"));
    for (const path of src) {
      for (const [, fn, template] of readFileSync(path, "utf8").matchAll(SLICE_CALL)) {
        const key = template!.replace(/\$\{[^}]*\}/g, "*");
        used.add(fn === "w" ? `${slice.replace("-", "_")}.${key}` : key);
      }
    }
  }
  expect([...used].filter((t) => !(t in SLICE_TEMPLATES)).sort(), "add these to SLICE_TEMPLATES with their values").toEqual([]);
  const missing = [...used].flatMap((template) =>
    SLICE_TEMPLATES[template]!()
      .map((value) => template.replace("*", value))
      .filter((key) => !hasMessage(key) && !hasMessage(`${key}_other`) && !hasMessage(`${key}_one`)),
  );
  expect(missing).toEqual([]);
});
