// N-031: nothing about the expert sits under a case, two cases with one name can be told apart, and
// "Start a new case" does not look switched off.
import { screen, within } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { beforeAll, expect, test } from "vitest";
import { registerMessages } from "../../foundation/i18n";
import { registerScreen } from "../../foundation/lib/screens";
import { signedIn } from "../../test/api";
import { CASE_A, CASE_B, caseCard, today, type Schemas } from "../../test/fixtures";
import { renderAt } from "../../test/render";

beforeAll(() => {
  registerMessages({ "n031.read.label": "{{count}} pages still to read", "n031.read.action": "Carry on reading", "n031.profile.label": "Your profile has {{count}} things missing", "n031.profile.action": "Finish your profile" });
  registerScreen("n031_reader", ({ caseId }) => `/cases/${caseId}/cards`);
  registerScreen("n031_profile", () => "/profile");
});

type Need = Schemas["NeedsYouItem"];
const need = (over: Partial<Need>): Need => ({ kind: "pages", case_id: CASE_A, rank: 10, label_key: "n031.read.label", action_key: "n031.read.action", screen: "n031_reader", count: 12, minutes: null, due_at: null, params: {}, ...over });

test("something about your profile is its own row, never under a case", async () => {
  const profile = need({ kind: "profile", rank: 40, label_key: "n031.profile.label", action_key: "n031.profile.action", screen: "n031_profile", count: 4 });
  signedIn({ today: today({ cases: [caseCard({ case_id: CASE_A, label: "Mrs A" })], needs_you: [need({}), profile] }) });
  renderAt("/today");
  const needs = await screen.findByRole("region", { name: "2 things need you" });
  const [first, second] = within(needs).getAllByRole("listitem") as [HTMLElement, HTMLElement];
  expect(first).toHaveTextContent("Mrs A");
  expect(first).not.toHaveTextContent("Your profile");
  expect(second).toHaveTextContent("Your profile has 4 things missing");
  expect(second).not.toHaveTextContent("Mrs A");
});

const twins = [
  { ...caseCard({ case_id: CASE_A, label: "New case", status: "draft" }), created_at: "2026-12-03T09:00:00Z" },
  { ...caseCard({ case_id: CASE_B, label: "New case", status: "draft" }), created_at: "2026-12-05T09:00:00Z" },
];

test.each(["/today", "/cases"])("on %s two cases with one name say when each was started", async (path) => {
  signedIn({ today: today({ cases: twins }) });
  renderAt(path);
  expect(await screen.findByText(/Started 3 December/)).toBeInTheDocument();
  expect(screen.getByText(/Started 5 December/)).toBeInTheDocument();
});

test("'Start a new case' is drawn as a live button, and a press shows", () => {
  const css = readFileSync(resolve(process.cwd(), "src/foundation/ui/styles.css"), "utf8");
  expect(css).toMatch(/\.av-today__new\.av-button--secondary \{[^}]*border-color: var\(--green\)/);
  expect(css).toMatch(/\.av-button:not\(\[disabled\]\):active \{[^}]*transform/);
});
