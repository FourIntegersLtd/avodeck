// @vitest-environment node
// Every key the code asks for exists in the base language file, and no value is empty.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "vitest";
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
