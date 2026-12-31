// S04 New case: who the case is for, the pack, the side; then the letter, what was found in it (suggestions
// the expert accepts one by one, never applied by themselves), who instructed them (jointly or not), the
// parties, a duplicate warning and oral instructions.
import { act, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { http, HttpResponse, json, server } from "../../test/api";
import { FakeEventSource, liveJob } from "../../test/eventSource";
import { CASE_A, CASE_B } from "../../test/fixtures";
import { axeViolations, renderAt } from "../../test/render";
import { caseItem, casePack, identifierLabel, inCase, launchWords, type PackRun } from "./testing";

const IV = "b1111111-1111-4111-8111-111111111111";

function details(run: PackRun, opts: { reading?: boolean; suggestions?: Array<Partial<{ id: string; field: string; value: string }>> } = {}) {
  inCase(run);
  server.use(
    http.get("/v1/cases/:caseId", () => HttpResponse.json(caseItem(run, { due_date: null }), { headers: { etag: '"3"' } })),
    http.get("/v1/cases/:caseId/instructions", () => json([])),
    http.get("/v1/cases/:caseId/parties", () => json([])),
    http.get("/v1/cases/:caseId/instructing-parties", () => json({ current: [], history: [], joint: false })),
    http.get("/v1/cases/:caseId/prefill", () =>
      json({
        reading: opts.reading ?? false,
        rejected: 0,
        suggestions: (opts.suggestions ?? []).map((s, i) => ({
          id: s.id ?? `d000000${i}-1111-4111-8111-111111111111`,
          field: s.field ?? "due_date",
          value: s.value ?? "2026-11-30",
          status: "suggested",
          word_ids: ["p1-w4"],
          decided_at: null,
          instruction_version_id: IV,
        })),
      }),
    ),
  );
}

describe.each<PackRun>(["launch", "fixture"])("under the %s packs", (run) => {
  test("the case details page shows who instructed you in the pack's words, and passes axe", async () => {
    details(run, { suggestions: [{ field: "party_role", value: "other_side" }] });
    const { container } = renderAt(`/cases/${CASE_A}/details`);
    expect(await screen.findByRole("heading", { level: 1, name: "Set up the case" })).toBeInTheDocument();
    const found = await screen.findByRole("region", { name: "Here's what we read in the letter" });
    const words = casePack(run).party_roles.find((r) => r.key === "other_side")!.label!;
    expect(await within(found).findByText(new RegExp(words, "i"))).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Who instructed you?" })).toBeInTheDocument();
    if (run === "fixture") expect(document.body.textContent).not.toMatch(launchWords());
    expect(await axeViolations(container)).toEqual([]);
  });
});

test("when the letter has been read the suggestions appear on the case stream's word, with no refresh", async () => {
  details("launch", { reading: true });
  renderAt(`/cases/${CASE_A}/details`);
  expect(await screen.findByText("We're reading the letter.", { exact: false })).toBeInTheDocument();
  await waitFor(() => expect(FakeEventSource.open()).toHaveLength(1));
  act(() => FakeEventSource.open()[0]!.emitJobs([liveJob({ id: "pf", kind: "extract_prefill", status: "running" })]));
  details("launch", { suggestions: [{ field: "due_date", value: "2026-11-30" }] });
  act(() => FakeEventSource.open()[0]!.emitJobs([liveJob({ id: "pf", kind: "extract_prefill", status: "done" })])); // a later change, not the first snapshot
  await waitFor(() => expect(screen.getByLabelText("When is your report due?")).toHaveValue("2026-11-30"), { timeout: 4000 });
  expect(screen.queryByText("We're reading the letter.", { exact: false })).toBeNull();
});

test("adding who instructed you sends their type in the pack's key, and a second one makes it joint", async () => {
  details("launch");
  const sent: unknown[] = [];
  server.use(
    http.post("/v1/cases/:caseId/instructing-parties", async ({ request }) => {
      const body = (await request.json()) as Record<string, string>;
      sent.push(body);
      const party = { id: `e${sent.length}111111-1111-4111-8111-111111111111`, effective_from: "2026-10-17", effective_to: null, email: null, reference: null, replaces_id: null, ...body };
      server.use(
        http.get("/v1/cases/:caseId/instructing-parties", () => json({ current: sent.map((b, i) => ({ ...party, ...(b as object), id: `e${i + 1}111111-1111-4111-8111-111111111111` })), history: [], joint: sent.length > 1 })),
      );
      return json(party, 201);
    }),
  );
  const { user } = renderAt(`/cases/${CASE_A}/details`);
  const who = await screen.findByRole("region", { name: "Who instructed you?" });
  await user.type(within(who).getByLabelText("Name of the person who instructed you"), "Ms Rees");
  await user.type(within(who).getByLabelText("Firm or organisation"), "Rees & Co");
  await user.click(screen.getByRole("button", { name: "Save case details" }));
  await waitFor(() => expect(sent).toEqual([{ type_key: "lawyer", name: "Ms Rees", firm: "Rees & Co" }]));
  expect(await within(who).findByText("Ms Rees, Rees & Co")).toBeInTheDocument();
  await user.click(within(who).getByRole("button", { name: "Add another (if you're instructed jointly)" }));
  await user.type(within(who).getByLabelText("Name of the person who instructed you"), "Mr Hale");
  await user.type(within(who).getByLabelText("Firm or organisation"), "Hale LLP");
  await user.click(screen.getByRole("button", { name: "Save case details" }));
  expect(await within(who).findByText("You're instructed jointly. Notes go to everyone who instructed you.")).toBeInTheDocument();
});

test("a matching identifier warns that this may be a case you already have", async () => {
  details("launch");
  let checked: unknown;
  server.use(
    http.post("/v1/cases/duplicate-check", async ({ request }) => {
      checked = await request.json();
      return json({ matches: [{ case_id: CASE_B, label: "Mrs A (2025)", same_instructing_party: true }] });
    }),
    http.put("/v1/cases/:caseId/subject-key", () => new HttpResponse(null, { status: 204 })),
  );
  const { user } = renderAt(`/cases/${CASE_A}/details`);
  const same = await screen.findByRole("region", { name: "Have you had a case about this person before?" });
  await user.type(within(same).getByLabelText(identifierLabel("launch")), "9434765919");
  await user.click(within(same).getByRole("button", { name: "Check" }));
  await waitFor(() => expect(checked).toEqual({ identifier: "9434765919", jurisdiction: "gb-eaw" }));
  expect(await within(same).findByText("You may already have a case about this person: Mrs A (2025).")).toBeInTheDocument();
});

test("oral instructions are typed or dictated and saved with the date", async () => {
  details("launch");
  let sent: unknown;
  server.use(
    http.put("/v1/cases/:caseId/oral-instructions", async ({ request }) => {
      sent = await request.json();
      return json({ id: "f5555555-5555-4555-8555-555555555555", version_no: 2, received_on: "2026-10-03", source: "typed", text: "Concentrate on May." });
    }),
  );
  const { user } = renderAt(`/cases/${CASE_A}/details`);
  const oral = await screen.findByRole("region", { name: "Were you told anything by phone that isn't in the letter?" });
  await user.type(within(oral).getByLabelText("What you were told"), "Concentrate on May.");
  await user.type(within(oral).getByLabelText("When were you told?"), "2026-10-03");
  await user.click(screen.getByRole("button", { name: "Save case details" }));
  await waitFor(() => expect(sent).toEqual({ received_on: "2026-10-03", text: "Concentrate on May." }));
  expect(await screen.findByText("Saved")).toBeInTheDocument();
  expect(within(oral).getByLabelText("What you were told")).toHaveValue("Concentrate on May.");
});

test("adding the letter uploads it, records it as the letter and starts reading it", async () => {
  details("launch");
  const calls: string[] = [];
  let instruction: unknown;
  server.use(
    http.post("/v1/cases/:caseId/uploads", async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      calls.push(`start:${String(body.kind)}:${String(body.size)}`);
      return json({ upload_id: "a6666666-6666-4666-8666-666666666666", chunk_size: 8_388_608, chunk_count: 1 }, 201);
    }),
    http.put("/v1/uploads/:id/chunks/:n", ({ params }) => {
      calls.push(`chunk:${String(params.n)}`);
      return new HttpResponse(null, { status: 204 });
    }),
    http.post("/v1/uploads/:id/complete", () => {
      calls.push("complete");
      return json({ document_id: "b7777777-7777-4777-8777-777777777777" });
    }),
    http.post("/v1/cases/:caseId/instructions", async ({ request }) => {
      instruction = await request.json();
      return json({ id: IV, kind: "letter", version_no: 1, document_id: "b7777777-7777-4777-8777-777777777777", job_id: "c8888888-8888-4888-8888-888888888888", locked: false, received_on: null, reopens_questions: false }, 201);
    }),
    http.post("/v1/cases/:caseId/prefill", () => {
      calls.push("prefill");
      return json({ job_id: "d9999999-9999-4999-8999-999999999999" }, 202);
    }),
  );
  const { user } = renderAt(`/cases/${CASE_A}/details`);
  const letter = await screen.findByRole("region", { name: "Letter of instruction" });
  await user.upload(within(letter).getByLabelText("Add the letter of instruction"), new File([new Uint8Array(1000)], "letter.pdf", { type: "application/pdf" }));
  await waitFor(() => expect(calls).toEqual(["start:instructions:1000", "chunk:1", "complete", "prefill"]));
  expect(instruction).toEqual({ kind: "letter", document_id: "b7777777-7777-4777-8777-777777777777" });
  expect(await within(letter).findByText("We're reading the letter. This takes a minute or two.")).toBeInTheDocument();
});
