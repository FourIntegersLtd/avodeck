// A case that left `processing` with no pages (the scan refused the only records file) must not look finished:
// the bundle screen and Case home say no pages could be read and offer to add the records.
import { screen } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import type { Schemas } from "../../foundation/platform-client";
import { http, json, server, signedIn } from "../../test/api";
import { fixturePack, launchPack } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { CASE_ID, summary, theCase } from "./testData";

const doc = (id: number, kind: string, filename: string, reason: string | null) => ({
  id: `d3000000-0000-4000-8000-00000000000${id}`,
  kind,
  filename,
  pages: null,
  first_page_no: null,
  last_page_no: null,
  received_on: null,
  obtained_how: null,
  bundle_version: 1,
  unreadable_reason: reason,
});
const LETTER = doc(1, "letter", "letter.pdf", null);
const REFUSED = doc(2, "records", "records.pdf", "infected");
const NOTHING_READ = "We couldn't read your patient records";
const ADD = "Add the patient's records";

function mock(pack: Schemas["CasePack"], documents: unknown[], processing = false) {
  signedIn({ pack });
  const steps = pack.workflow_steps as Array<{ key: string; screens?: string[] }>;
  server.use(
    http.get(`/v1/cases/${CASE_ID}`, () =>
      json({ ...theCase(), stage: steps[1]!.key, carry_on: { step: steps[1]!.key, screens: [] } }),
    ),
    http.get(`/v1/cases/${CASE_ID}/bundle/summary`, () =>
      json(summary(pack, { pages: 0, by_source: [], versions: [], duplicates: 0, quarantine_suggestions: [], exhibits: [], foreign_language: [], processing, documents: documents as Schemas["BundleSummary"]["documents"] } as Partial<Schemas["BundleSummary"]>)),
    ),
    http.get(`/v1/cases/${CASE_ID}/missing-items`, () => json({ items: [], gaps: 0 })),
    http.get(`/v1/cases/${CASE_ID}/progress`, () => json({ read: 0, total: 0, seconds_left: 0 })),
    http.get(`/v1/cases/${CASE_ID}/steps/progress`, () => json({ steps: [] })),
    http.get(`/v1/cases/${CASE_ID}/questions`, () => json({ questions: [], assumptions: [], locked: false, instruction_version_id: null })),
  );
}

describe.each([
  { name: "launch packs", pack: launchPack },
  { name: "fixture packs", pack: fixturePack },
])("no pages could be read ($name)", ({ pack }) => {
  test("bundle screen: a letter beside a refused records file is not 'still preparing'", async () => {
    mock(pack, [LETTER, REFUSED]);
    renderAt(`/cases/${CASE_ID}/bundle`);
    expect(await screen.findByRole("heading", { level: 1, name: NOTHING_READ })).toBeVisible();
    expect(screen.getByRole("link", { name: ADD })).toBeVisible();
    expect(screen.queryByRole("button", { name: "Start preparing again" })).toBeNull();
  });

  test("bundle screen: a letter alone means the records are not added yet", async () => {
    mock(pack, [LETTER]);
    renderAt(`/cases/${CASE_ID}/bundle`);
    expect(await screen.findByText("You haven't added the patient's records yet.")).toBeVisible();
    expect(screen.getByRole("link", { name: ADD })).toBeVisible();
  });

  test("Case home says no pages could be read, offers the records and the reasons", async () => {
    mock(pack, [LETTER, REFUSED]);
    renderAt(`/cases/${CASE_ID}/home`);
    expect(await screen.findByText(NOTHING_READ)).toBeVisible();
    expect(screen.getByRole("link", { name: ADD })).toBeVisible();
    expect(screen.getByRole("link", { name: "See why" })).toHaveAttribute("href", `/cases/${CASE_ID}/bundle`);
  });

  test("Case home says nothing of the kind while the files are still being checked", async () => {
    mock(pack, [LETTER, doc(2, "records", "records.pdf", null)], true);
    renderAt(`/cases/${CASE_ID}/home`);
    expect(await screen.findByRole("heading", { level: 1, name: "Your papers for this case" })).toBeVisible();
    expect(screen.queryByText(NOTHING_READ)).toBeNull();
  });
});
