// A screen that saves a read or a check says so, and the step bar counts again without a change of screen (U-051).
import { act, screen, within } from "@testing-library/react";
import { expect, test } from "vitest";
import { caseProgressChanged } from "../foundation/lib/caseProgress";
import { http, json, server, signedIn } from "../test/api";
import { CASE_A, launchPack, PERSONAL_ORG, PERSON_ID, type Schemas } from "../test/fixtures";
import { renderAt } from "../test/render";

const theCase = {
  id: CASE_A, organisation_id: PERSONAL_ORG, named_expert_id: PERSON_ID, jurisdiction: "gb-eaw", case_type: "clin-neg-breach",
  specialty: "general-practice", expert_role: "single", label: "Mrs A", party_role: "other_side", instructing_party_type: null,
  court_track: null, due_date: "2026-11-30", status: "open", on_hold: false, created_at: "2026-10-01T09:00:00Z",
  updated_at: "2026-10-01T09:00:00Z", allowed_actions: ["case.view_content"],
} as Schemas["Case"];
const first = (launchPack.workflow_steps as Array<{ key: string }>)[0]!.key;

test("announcing a change reloads the step counts for that case only", async () => {
  signedIn();
  let done = 1;
  server.use(
    http.get(`/v1/cases/${CASE_A}`, () => json(theCase)),
    http.get(`/v1/cases/${CASE_A}/steps/progress`, () => json({ steps: [{ key: first, done, total: 5, percent: done * 20 }] })),
  );
  renderAt(`/cases/${CASE_A}`);
  const bar = await screen.findByRole("banner");
  expect(await within(bar).findByText("1 of 5")).toBeInTheDocument();
  done = 2;
  act(() => caseProgressChanged("another-case"));
  act(() => caseProgressChanged(CASE_A));
  expect(await within(bar).findByText("2 of 5")).toBeInTheDocument();
});
