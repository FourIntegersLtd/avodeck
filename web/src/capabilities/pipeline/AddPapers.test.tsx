// Add more papers: pick files, say what they are and how and when they arrived, upload them as one
// new delivery, follow the processing, and go back to the case home. Runs under both pack sets.
import { act, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, onTestFinished, test, vi } from "vitest";
import { timing } from "../../foundation/lib/chunkedUpload";
import type { Schemas } from "../../foundation/platform-client";
import { http, json, server, signedIn } from "../../test/api";
import { FakeEventSource, liveJob } from "../../test/eventSource";
import { fixturePack, launchPack } from "../../test/fixtures";
import { axeViolations, renderAt } from "../../test/render";
import { CASE_ID, JOB, summary, theCase, VIEWER_ACTIONS } from "./testData";

const PATH = `/cases/${CASE_ID}/papers/add`;
const DOC_A = "d3000000-0000-4000-8000-000000000001";
const DOC_B = "d3000000-0000-4000-8000-000000000002";
const pdf = (name: string) => new File([new Uint8Array(300)], name, { type: "application/pdf" });

function mock(pack: Schemas["CasePack"], opts: { empty?: boolean; actions?: string[]; failUpload?: boolean} = {}) {
  signedIn({ pack });
  const seen = { starts: [] as Array<Record<string, unknown>>, chunks: 0, patches: [] as Array<{ id: string; body: Record<string, unknown> }>, appends: [] as unknown[] };
  const ids = [DOC_A, DOC_B];
  server.use(
    http.get(`/v1/cases/${CASE_ID}`, () => json(theCase(opts.actions ? { allowed_actions: opts.actions } : {}))),
    http.get(`/v1/cases/${CASE_ID}/bundle/summary`, () => json(summary(pack, opts.empty ? { documents: [], pages: 0 } : {}))),
    http.get(`/v1/cases/${CASE_ID}/progress`, () => json({ read: 0, total: 0, seconds_left: 0 })),
    http.get(`/v1/cases/${CASE_ID}/steps/progress`, () => json({ steps: [] })),
    http.get(`/v1/cases/${CASE_ID}/questions`, () => json({ questions: [], assumptions: [], locked: false, instruction_version_id: null })),
    http.post(`/v1/cases/${CASE_ID}/uploads`, async ({ request }) => {
      if (opts.failUpload) return json({ code: "internal", message: "no" }, 500);
      seen.starts.push((await request.json()) as Record<string, unknown>);
      return json({ upload_id: "a6666666-6666-4666-8666-666666666666", chunk_size: 8_388_608, chunk_count: 1 }, 201);
    }),
    http.put("/v1/uploads/:id/chunks/:n", () => {
      seen.chunks += 1;
      return new Response(null, { status: 204 });
    }),
    http.post("/v1/uploads/:id/complete", () => json({ document_id: ids[seen.chunks - 1] })),
    http.patch(`/v1/cases/${CASE_ID}/documents/:docId`, async ({ params, request }) => {
      seen.patches.push({ id: String(params.docId), body: (await request.json()) as Record<string, unknown> });
      return json({ id: params.docId });
    }),
    http.post(`/v1/cases/${CASE_ID}/documents/append`, async ({ request }) => {
      seen.appends.push(await request.json());
      return json({ job_id: JOB, bundle_version: 2 }, 202);
    }),
  );
  return seen;
}

describe.each([
  ["launchPack", launchPack],
  ["fixturePack", fixturePack],
])("Add more papers (%s)", (_name, pack) => {
  test("shows the choices, keeps the one main action off until files are chosen, and has no axe violations", async () => {
    mock(pack);
    const { container } = renderAt(PATH);
    expect(await screen.findByRole("heading", { name: "Add more papers" })).toBeVisible();
    expect(screen.getByRole("radiogroup", { name: "What are they?" })).toBeVisible();
    expect(screen.getByRole("radiogroup", { name: "How did they reach you?" })).toBeVisible();
    expect(screen.getByLabelText("Date they arrived")).toBeVisible();
    expect(screen.getByRole("button", { name: "Add these papers" })).toBeDisabled();
    expect(await axeViolations(container)).toEqual([]);
  });

  test("first upload: the case has no documents, so the wording is about adding the patient's records", async () => {
    mock(pack, { empty: true });
    renderAt(PATH);
    expect(await screen.findByRole("heading", { name: "Add the patient's records" })).toBeVisible();
    expect(screen.queryByText(/already read/)).toBeNull();
    expect(screen.queryByRole("heading", { name: "Add more papers" })).toBeNull();
  });

  test("shows no heading until the summary has answered, and the neutral one if it fails", async () => {
    mock(pack);
    server.use(http.get(`/v1/cases/${CASE_ID}/bundle/summary`, () => json({ code: "internal", message: "no" }, 500)));
    renderAt(PATH);
    expect(await screen.findByRole("heading", { name: "Add papers" })).toBeVisible();
    expect(screen.queryByRole("heading", { name: "Add more papers" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Add the patient's records" })).toBeNull();
  });

  test("while the summary is loading there is no heading that could be wrong", async () => {
    mock(pack);
    server.use(http.get(`/v1/cases/${CASE_ID}/bundle/summary`, () => new Promise<Response>(() => undefined)));
    renderAt(PATH);
    expect(await screen.findByRole("radiogroup", { name: "What are they?" })).toBeVisible();
    expect(screen.queryByRole("heading", { name: /^Add/ })).toBeNull();
  });

  test("uploads every file as later records of the chosen kind, records how and when they arrived, then follows the job", async () => {
    const seen = mock(pack);
    const { user } = renderAt(PATH);
    await user.upload(await screen.findByLabelText("Choose files"), [pdf("a.pdf"), pdf("b.pdf")]);
    expect(screen.getByText("a.pdf")).toBeVisible();
    expect(screen.getByText("b.pdf")).toBeVisible();
    await user.click(screen.getByRole("radio", { name: "Other papers" }));
    await user.click(screen.getByRole("radio", { name: "Sent by the instructing party" }));
    await user.click(screen.getByRole("button", { name: "Add these papers" }));

    await waitFor(() => expect(seen.appends).toEqual([{ document_ids: [DOC_A, DOC_B] }]));
    expect(seen.starts.map((s) => [s.filename, s.kind, s.append])).toEqual([["a.pdf", "other", true], ["b.pdf", "other", true]]);
    expect(seen.patches.map((p) => p.id)).toEqual([DOC_A, DOC_B]);
    expect(seen.patches[0]!.body).toMatchObject({ obtained_how: "Sent by the instructing party" });
    expect(String(seen.patches[0]!.body.received_on)).toMatch(/^\d{4}-\d{2}-\d{2}$/);

    await waitFor(() => expect(FakeEventSource.open()).toHaveLength(1));
    const stream = FakeEventSource.open()[0]!;
    expect(stream.url).toMatch(new RegExp(`/v1/cases/${CASE_ID}/events$`));
    act(() => stream.emitJobs([liveJob({ id: JOB, kind: "append_documents", status: "running", step: "ocr", pct: 40 })]));
    expect(await screen.findByText("Reading every page")).toBeVisible();
    act(() => stream.emitJobs([liveJob({ id: JOB, kind: "append_documents", status: "done", step: "missing", pct: 100 })]));
    // the screen says it, and so does the toast from the job watch on the same stream
    const done = await screen.findByRole("heading", { name: "Your new papers are ready." });
    expect(done).toBeVisible();
    const back = screen.getByRole("link", { name: "Back to your papers" });
    expect(back).toHaveAttribute("href", `/cases/${CASE_ID}/home`);
    expect(within(back).queryByText("Add these papers")).toBeNull();
  }, 15000);

  test("a part that is slow to arrive shows its step, and leaving the page cancels the upload", async () => {
    const seen = mock(pack);
    let cancels = 0;
    let release: () => void = () => undefined;
    const held = new Promise<void>((r) => (release = r));
    onTestFinished(() => release());
    server.use(
      http.put("/v1/uploads/:id/chunks/:n", async () => (await held, new Response(null, { status: 204 }))),
      http.post("/v1/uploads/:id/cancel", () => (cancels += 1, json({ status: "cancelled" }))),
    );
    const { user, unmount } = renderAt(PATH);
    await user.upload(await screen.findByLabelText("Choose files"), pdf("a.pdf"));
    await user.click(screen.getByRole("button", { name: "Add these papers" }));
    expect(await screen.findByRole("button", { name: "Sending your file…" })).toBeVisible();
    unmount();
    await waitFor(() => expect(cancels).toBe(1));
    expect(seen.appends).toEqual([]);
  });

  test("a failed upload says so in plain words and keeps the files so the expert can try again", async () => {
    // The start is tried again for five minutes of failing (chunkedUpload.ts); take the waiting out.
    let clock = 0;
    const real = { ...timing };
    timing.sleep = async (ms) => void (clock += ms);
    timing.now = () => clock;
    onTestFinished(() => void Object.assign(timing, real));
    mock(pack, { failUpload: true });
    const { user } = renderAt(PATH);
    await user.upload(await screen.findByLabelText("Choose files"), pdf("a.pdf"));
    await user.click(screen.getByRole("button", { name: "Add these papers" }));
    expect(await screen.findByText(/couldn't be saved/)).toBeVisible();
    expect(screen.getByText("a.pdf")).toBeVisible();
    expect(screen.getByRole("button", { name: "Add these papers" })).toBeEnabled();
  });

  test("someone who may not upload is told so and sees no upload control", async () => {
    mock(pack, { actions: VIEWER_ACTIONS });
    renderAt(PATH);
    expect(await screen.findByText("Only the person who was instructed can add papers to this case.")).toBeVisible();
    expect(screen.queryByLabelText("Choose files")).toBeNull();
  });
});

test("the arrival date starts as the day on this device, not the UTC day", async () => {
  const before = process.env.TZ;
  process.env.TZ = "Pacific/Auckland";
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-12-22T23:30:00Z"));
  onTestFinished(() => {
    vi.useRealTimers();
    if (before === undefined) delete process.env.TZ;
    else process.env.TZ = before;
  });
  mock(launchPack);
  renderAt(PATH);
  const field = await screen.findByLabelText("Date they arrived");
  expect(field).toHaveValue("2026-12-23");
  expect(field).toHaveAttribute("max", "2026-12-23");
});
