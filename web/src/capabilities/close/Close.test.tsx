// S26 Close the case: keep your copies, how long we hold the records, proof of deletion, pause
// deletion, and closing. Pack words (retention years, the instructing party) come from the pack
// fixtures, so this file names none itself.
import { act, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { expect, test, vi } from "vitest";
import { t } from "../../foundation/i18n";
import { registerScreen } from "../../foundation/lib/screens";
import type { Schemas } from "../../foundation/platform-client";
import { apiError, http, json, server, signedIn } from "../../test/api";
import { FakeEventSource, liveJob } from "../../test/eventSource";
import { CASE_A, fixturePack, launchPack } from "../../test/fixtures";
import { axeViolations, renderUi } from "../../test/render";
import { Close } from "./Close";
import { closeRoutes } from "./index";
import { CLOSE_MESSAGES } from "./words";

const EXPERT_ACTIONS = [
  "case.view_metadata", "case.export", "case.retention", "case.delete_now", "case.settle", "case.archive",
  "case.reopen", "legal_hold.set", "legal_hold.release", "case.view_certificate",
];
const ADMIN_ACTIONS = ["case.view_metadata", "case.export", "case.retention", "case.view_certificate"];

function theCase(over: Partial<Schemas["Case"]> = {}): Schemas["Case"] {
  return {
    allowed_actions: EXPERT_ACTIONS, case_type: "clin-neg-breach", court_track: null, created_at: "2026-01-05T09:00:00Z",
    due_date: null, expert_role: "single", id: CASE_A, instructing_party_type: null, jurisdiction: "gb-eaw",
    label: "Mrs A", named_expert_id: "11111111-1111-4111-8111-111111111111", on_hold: false,
    organisation_id: "22222222-2222-4222-8222-222222222222", party_role: null, specialty: "general-practice",
    status: "settled", updated_at: "2026-01-05T09:00:00Z", ...over,
  } as Schemas["Case"];
}

function summary(over: Partial<Schemas["CloseSummary"]> = {}): Schemas["CloseSummary"] {
  return {
    case_id: CASE_A, status: "settled", settled_at: "2027-07-14T10:00:00Z", retention_policy: "keep_default",
    delete_after: "2033-07-14", retention_years: launchPack.retention_years, ever_served: true, holds: [], active_holds: [], paused_until: null, held: false,
    deletion_started: false, deleted_at: null, job_id: null, ...over,
  };
}

const TYPE_NAME = "Care that fell short (a pack name)";

type Sent = { method: string; path: string; body: unknown };

function serve(opts: { item?: Schemas["Case"]; close?: Schemas["CloseSummary"]; pack?: Schemas["CasePack"] } = {}) {
  signedIn({ pack: opts.pack });
  const sent: Sent[] = [];
  let close = opts.close ?? summary();
  const record = async (request: Request) => {
    const text = await request.text();
    sent.push({ method: request.method, path: new URL(request.url).pathname, body: text ? JSON.parse(text) : null });
  };
  server.use(
    http.get("/v1/packs", () =>
      json([{ jurisdiction: { code: "gb-eaw", name: "J", version: "1" }, case_type: { code: "clin-neg-breach", name: TYPE_NAME, version: "1" },
        specialty: { code: "general-practice", name: "S", version: "1" }, expert_roles: ["single"] }])),
    http.get(`/v1/cases/${CASE_A}`, () => json(opts.item ?? theCase())),
    http.get(`/v1/cases/${CASE_A}/close`, () => json(close)),
    http.get(`/v1/cases/${CASE_A}/export/files`, () =>
      json({ files: [
        { kind: "reports", count: 2, selected: true }, { kind: "method", count: 5, selected: true },
        { kind: "reads", count: 40, selected: true }, { kind: "invoice", count: 1, selected: false },
      ] })),
    http.put(`/v1/cases/${CASE_A}/retention`, async ({ request }) => {
      await record(request);
      close = { ...close, retention_policy: (sent.at(-1)!.body as { policy: string }).policy };
      return json(close);
    }),
    http.post(`/v1/cases/${CASE_A}/settle`, async ({ request }) => {
      await record(request);
      close = { ...close, status: "settled" };
      return json(close);
    }),
    http.post(`/v1/cases/${CASE_A}/legal-holds`, async ({ request }) => {
      await record(request);
      const hold = { id: "66666666-6666-4666-8666-666666666666", reason: "appeal", until: null, set_by: theCase().named_expert_id, created_at: "2027-07-20T10:00:00Z", released_at: null };
      close = { ...close, holds: [hold], active_holds: [hold], paused_until: null, held: true };
      return json(hold, 201);
    }),
  );
  return { sent, record };
}

// The app shell supplies the page's one main landmark; the screen renders inside it.
function renderClose() {
  return renderUi(
    <MemoryRouter initialEntries={[`/cases/${CASE_A}/close`]}>
      <main id="main">
        <Routes>
          <Route path="cases/:caseId/close" element={<Close />} />
        </Routes>
      </main>
    </MemoryRouter>,
  );
}

test("a settled case shows the three decisions with the pack's years, and passes axe", async () => {
  serve();
  const { container } = renderClose();
  expect(await screen.findByRole("heading", { level: 1, name: CLOSE_MESSAGES["close.heading.settled"] })).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: CLOSE_MESSAGES["close.copies.heading"] })).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: CLOSE_MESSAGES["close.keep.heading"] })).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: CLOSE_MESSAGES["close.proof.heading"] })).toBeInTheDocument();
  const keep = screen.getByRole("radio", { name: new RegExp(`${launchPack.retention_years}`) });
  expect(keep).toBeChecked();
  expect(screen.getAllByText(/2033/).length).toBeGreaterThan(0); // the certificate preview and the scheduled line both show it
  expect(await axeViolations(container)).toEqual([]);
});

test("an organisation limit shorter than the pack's years turns the usual choice off and says why", async () => {
  const limit = launchPack.retention_years - 1;
  serve({ close: summary({ retention_policy: "return_then_delete", max_retention_years: limit }) });
  renderClose();
  const keep = await screen.findByRole("radio", { name: new RegExp(`${launchPack.retention_years}`) });
  expect(keep).toBeDisabled();
  expect(screen.getByText(new RegExp(CLOSE_MESSAGES["close.keep.limited"]!.replace("{{years}}", `${limit}`)))).toBeInTheDocument();
  expect(screen.getByRole("radio", { name: new RegExp(CLOSE_MESSAGES["close.keep.return_then_delete_plain"]!) })).toBeEnabled();
});

test("an organisation limit that is long enough changes nothing", async () => {
  serve({ close: summary({ max_retention_years: launchPack.retention_years }) });
  renderClose();
  expect(await screen.findByRole("radio", { name: new RegExp(`${launchPack.retention_years}`) })).toBeEnabled();
  expect(screen.queryByText(/organisation allows/)).not.toBeInTheDocument();
});

test("inside the app shell's main area it adds no second main landmark", async () => {
  serve();
  const { container } = renderUi(
    <MemoryRouter initialEntries={[`/cases/${CASE_A}/close`]}>
      <main id="main">
        <Routes>
          <Route path="cases/:caseId/close" element={<Close />} />
        </Routes>
      </main>
    </MemoryRouter>,
  );
  await screen.findByRole("heading", { level: 1, name: CLOSE_MESSAGES["close.heading.settled"] });
  expect(screen.getAllByRole("main")).toHaveLength(1);
  expect(await axeViolations(container)).toEqual([]);
});

test("delete now is not offered once a report was sent", async () => {
  serve();
  renderClose();
  const deleteNow = await screen.findByRole("radio", { name: new RegExp(CLOSE_MESSAGES["close.keep.delete_now"]!) });
  expect(deleteNow).toBeDisabled();
  expect(screen.getByText(CLOSE_MESSAGES["close.keep.delete_now_served"]!)).toBeInTheDocument();
});

test("the return choice names the instructing party in the pack's words and is saved", async () => {
  const party = fixturePack.instructing_party_types[0]!;
  const { sent } = serve({ pack: fixturePack, item: theCase({ instructing_party_type: party.key }) });
  const { user } = renderClose();
  const back = await screen.findByRole("radio", { name: new RegExp(party.label!) });
  await user.click(back);
  expect(screen.queryByRole("button", { name: CLOSE_MESSAGES["close.keep.save"] })).not.toBeInTheDocument();
  await waitFor(() => expect(sent).toContainEqual({ method: "PUT", path: `/v1/cases/${CASE_A}/retention`, body: { policy: "return_then_delete" } }));
  expect(await screen.findByText(CLOSE_MESSAGES["close.keep.saved"]!)).toBeInTheDocument();
});

test("deleting now asks first", async () => {
  const { sent } = serve({ item: theCase({ status: "active" }), close: summary({ status: "active", settled_at: null, ever_served: false, retention_policy: null, delete_after: null }) });
  const { user } = renderClose();
  await user.click(await screen.findByRole("radio", { name: new RegExp(CLOSE_MESSAGES["close.keep.delete_now"]!) }));
  const dialog = await screen.findByRole("dialog", { name: CLOSE_MESSAGES["close.keep.confirm_title"] });
  await user.click(within(dialog).getByRole("button", { name: CLOSE_MESSAGES["close.keep.confirm_yes"] }));
  await waitFor(() => expect(sent).toContainEqual({ method: "PUT", path: `/v1/cases/${CASE_A}/retention`, body: { policy: "delete_now" } }));
});

test("pausing deletion asks why and until when, then shows it is paused", async () => {
  const { sent } = serve();
  const { user } = renderClose();
  await user.click(await screen.findByRole("button", { name: CLOSE_MESSAGES["close.hold.pause"] }));
  const dialog = await screen.findByRole("dialog", { name: CLOSE_MESSAGES["close.hold.dialog_title"] });
  await user.click(within(dialog).getByRole("radio", { name: CLOSE_MESSAGES["close.hold.reason.appeal"] }));
  await user.click(within(dialog).getByRole("button", { name: CLOSE_MESSAGES["close.hold.confirm"] }));
  await waitFor(() => expect(sent).toContainEqual({ method: "POST", path: `/v1/cases/${CASE_A}/legal-holds`, body: { reason: "appeal", until: null } }));
  expect(await screen.findByText(CLOSE_MESSAGES["close.hold.paused"]!)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: CLOSE_MESSAGES["close.hold.resume"] })).toBeInTheDocument();
});

test("files are got ready, then downloaded once", async () => {
  const { sent, record } = serve();
  const job = "77777777-7777-4777-8777-777777777777";
  server.use(
    http.post(`/v1/cases/${CASE_A}/export`, async ({ request }) => { await record(request); return json({ job_id: job }, 202); }),
    http.get(`/v1/cases/${CASE_A}/export/${job}/download`, () => new Response(new Blob(["PK"]), { headers: { "content-type": "application/zip" } })),
  );
  const { user } = renderClose();
  await user.click(await screen.findByRole("button", { name: "Download 3 files" }));
  expect(sent.find((s) => s.path.endsWith("/export"))?.body).toEqual({ files: ["reports", "method", "reads"] });
  await waitFor(() => expect(FakeEventSource.open()).toHaveLength(1));
  act(() => FakeEventSource.open()[0]!.emitJobs([liveJob({ id: job, kind: "export_case", status: "done" })]));
  const download = await screen.findByRole("button", { name: CLOSE_MESSAGES["close.copies.download"] });
  await user.click(download);
  expect(await screen.findByText(CLOSE_MESSAGES["close.copies.downloaded"]!)).toBeInTheDocument();
});

test("files that finished while the page was not listening are found with one question, not a spinner forever", async () => {
  serve();
  const job = "77777777-7777-4777-8777-777777777777";
  let asked = 0;
  server.use(
    http.post(`/v1/cases/${CASE_A}/export`, () => json({ job_id: job }, 202)),
    http.get(`/v1/jobs/${job}`, () => {
      asked += 1;
      return json({ id: job, case_id: CASE_A, kind: "export_case", status: "done", step: null, pct: null, eta_seconds: null, error_code: null, created_at: "", started_at: null, finished_at: null });
    }),
  );
  const { user } = renderClose();
  await user.click(await screen.findByRole("button", { name: "Download 3 files" }));
  await waitFor(() => expect(FakeEventSource.open()).toHaveLength(1));
  act(() => FakeEventSource.open()[0]!.emitJobs([])); // the job has aged out of the case's list
  expect(await screen.findByRole("button", { name: CLOSE_MESSAGES["close.copies.download"] })).toBeInTheDocument();
  expect(asked).toBe(1);
});

const realSetTimeout = globalThis.setTimeout;
/** Makes the long wait (a wait of exactly `ms`) last 20 ms, leaving every other timer alone. */
const shortenWait = (ms: number) =>
  vi.spyOn(globalThis, "setTimeout").mockImplementation(((fn: () => void, delay?: number, ...rest: unknown[]) => realSetTimeout(fn, delay === ms ? 20 : delay, ...rest)) as typeof setTimeout);

test("an export still running when the time is up says it is slow, keeps waiting, and does not invite a second one", async () => {
  serve();
  const job = "77777777-7777-4777-8777-777777777777";
  server.use(
    http.post(`/v1/cases/${CASE_A}/export`, () => json({ job_id: job }, 202)),
    http.get(`/v1/jobs/${job}`, () => json({ id: job, case_id: CASE_A, kind: "export_case", status: "running", step: null, pct: null, eta_seconds: null, error_code: null, created_at: "", started_at: null, finished_at: null })),
  );
  const timer = shortenWait(10 * 60_000);
  try {
    const { user } = renderClose();
    await user.click(await screen.findByRole("button", { name: "Download 3 files" }));
    await waitFor(() => expect(FakeEventSource.open()).toHaveLength(1));
    act(() => FakeEventSource.open()[0]!.emitJobs([liveJob({ id: job, kind: "export_case", status: "running" })]));
    expect(await screen.findByText(CLOSE_MESSAGES["close.copies.slow"]!)).toBeInTheDocument();
    expect(screen.queryByText(CLOSE_MESSAGES["close.copies.failed"]!)).toBeNull();
    expect(screen.getByRole("button", { name: "Download 3 files" })).toBeDisabled();
    act(() => FakeEventSource.open()[0]!.emitJobs([liveJob({ id: job, kind: "export_case", status: "done" })])); // it still finishes on the stream
    expect(await screen.findByRole("button", { name: CLOSE_MESSAGES["close.copies.download"] })).toBeInTheDocument();
    expect(screen.queryByText(CLOSE_MESSAGES["close.copies.slow"]!)).toBeNull();
  } finally {
    timer.mockRestore();
  }
});

test("a cancelled export says it failed and lets the button be pressed again", async () => {
  serve();
  const job = "77777777-7777-4777-8777-777777777777";
  server.use(http.post(`/v1/cases/${CASE_A}/export`, () => json({ job_id: job }, 202)));
  const { user } = renderClose();
  await user.click(await screen.findByRole("button", { name: "Download 3 files" }));
  await waitFor(() => expect(FakeEventSource.open()).toHaveLength(1));
  act(() => FakeEventSource.open()[0]!.emitJobs([liveJob({ id: job, kind: "export_case", status: "running" })]));
  act(() => FakeEventSource.open()[0]!.emitJobs([liveJob({ id: job, kind: "export_case", status: "cancelled" })]));
  expect(await screen.findByText(CLOSE_MESSAGES["close.copies.failed"]!)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Download 3 files" })).toBeEnabled();
});

test("an administrator is told the copy leaves out the medical records, and cannot settle", async () => {
  serve({ item: theCase({ allowed_actions: ADMIN_ACTIONS }) });
  renderClose();
  expect(await screen.findByText(CLOSE_MESSAGES["close.copies.admin_lead"]!)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: CLOSE_MESSAGES["close.hold.pause"] })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: CLOSE_MESSAGES["close.close.archive"] })).not.toBeInTheDocument();
});

test("an open case is closed with the one main button", async () => {
  const { sent } = serve({ item: theCase({ status: "served" }), close: summary({ status: "served", settled_at: null, delete_after: null }) });
  const { user } = renderClose();
  await user.click(await screen.findByRole("button", { name: CLOSE_MESSAGES["close.close.settle"] }));
  await waitFor(() => expect(sent.map((s) => s.path)).toContain(`/v1/cases/${CASE_A}/settle`));
});

test("a refused step shows plain words, never the code", async () => {
  serve({ item: theCase({ status: "served" }), close: summary({ status: "served", settled_at: null, delete_after: null }) });
  server.use(http.post(`/v1/cases/${CASE_A}/settle`, () => apiError(409, "conflict")));
  const { user } = renderClose();
  await user.click(await screen.findByRole("button", { name: CLOSE_MESSAGES["close.close.settle"] }));
  expect(await screen.findByText(CLOSE_MESSAGES["close.error.conflict"]!)).toBeInTheDocument();
  expect(screen.queryByText(/conflict/)).not.toBeInTheDocument();
});

test("a deleted case shows its certificate: counts and dates only", async () => {
  serve({
    item: theCase({ status: "deleted" }),
    close: summary({ status: "deleted", deletion_started: true, deleted_at: "2033-07-14T02:00:00Z" }),
  });
  server.use(
    http.get(`/v1/cases/${CASE_A}/deletion-certificate`, () =>
      json({ case_id: CASE_A, deleted_at: "2033-07-14T02:00:00Z", counts: { pages: 1231, documents: 3, storage_objects: 1240 }, hashes: {}, log_chain_heads: {}, backup_expiry_on: "2033-08-13", sent_to: ["named_expert"] }),
    ),
  );
  renderClose();
  expect(await screen.findByRole("heading", { level: 1, name: CLOSE_MESSAGES["close.heading.deleted"] })).toBeInTheDocument();
  expect(await screen.findByText(/2033/, { selector: "dd" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: CLOSE_MESSAGES["close.keep.save"] })).not.toBeInTheDocument();
});

test("after deletion only the certificate answers, and the screen still shows it", async () => {
  serve();
  server.use(
    http.get(`/v1/cases/${CASE_A}`, () => apiError(404, "not_found")),
    http.get(`/v1/cases/${CASE_A}/pack`, () => apiError(404, "not_found")),
    http.get(`/v1/cases/${CASE_A}/close`, () => apiError(404, "not_found")),
    http.get(`/v1/cases/${CASE_A}/deletion-certificate`, () =>
      json({ case_id: CASE_A, deleted_at: "2033-07-14T02:00:00Z", counts: { pages: 1231, storage_objects: 1240 }, hashes: {}, log_chain_heads: {}, backup_expiry_on: "2033-08-13", sent_to: ["named_expert"] }),
    ),
  );
  renderClose();
  expect(await screen.findByRole("heading", { level: 1, name: CLOSE_MESSAGES["close.heading.deleted"] })).toBeInTheDocument();
  expect(await screen.findByText(/2033/, { selector: "dd" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /try again/i })).not.toBeInTheDocument();
});

test("the screen is registered at the case's close path", () => {
  expect(closeRoutes.map((r) => r.path)).toEqual(["cases/:caseId/close"]);
});

// --- design match (docs/design/screens/S26-Close.dc.html) ---------------------------------------------

test("the bar names the case and the page title sits in the page, with the party and date underneath", async () => {
  const party = fixturePack.instructing_party_types[0]!;
  serve({ pack: fixturePack, item: theCase({ instructing_party_type: party.key }) });
  renderClose();
  const title = await screen.findByRole("heading", { level: 1, name: CLOSE_MESSAGES["close.heading.settled"] });
  expect(within(screen.getByRole("banner")).queryByRole("heading", { level: 1 })).not.toBeInTheDocument();
  expect(within(screen.getByRole("banner")).getByText("Mrs A")).toBeInTheDocument();
  expect(screen.getByRole("main")).toContainElement(title);
  expect(screen.getByText(new RegExp(`${party.label}.*2027`))).toBeInTheDocument();
});

test("each of the three decisions carries its step number", async () => {
  serve();
  renderClose();
  for (const [n, key] of [["1", "close.copies.heading"], ["2", "close.keep.heading"], ["3", "close.proof.heading"]] as const) {
    const section = (await screen.findByRole("heading", { name: CLOSE_MESSAGES[key] })).closest("section")!;
    expect(within(section).getByText(n)).toBeInTheDocument();
  }
});

test("the copies are listed with ticks and the proof section previews the certificate", async () => {
  serve();
  renderClose();
  const copies = (await screen.findByRole("heading", { name: CLOSE_MESSAGES["close.copies.heading"] })).closest("section")!;
  const boxes = await within(copies).findAllByRole("checkbox");
  expect(boxes.map((b) => (b as HTMLInputElement).checked)).toEqual([true, true, true, false]);
  expect(boxes[0]).toHaveAccessibleName(/Every version of your report/);
  const proof = screen.getByRole("heading", { name: CLOSE_MESSAGES["close.proof.heading"] }).closest("section")!;
  const preview = within(proof).getByRole("group", { name: CLOSE_MESSAGES["close.proof.certificate"] });
  expect(within(preview).getByText(/Mrs A/)).toBeInTheDocument();
  expect(within(preview).getByText(/2033/)).toBeInTheDocument();
  expect(within(preview).getByText(CLOSE_MESSAGES["close.proof.kept"]!)).toBeInTheDocument();
  expect(within(proof).getByText(/Scheduled for/)).toBeInTheDocument();
});

test("pausing deletion has its own card under the three, with its question and a plain button", async () => {
  serve();
  renderClose();
  const heading = await screen.findByRole("heading", { level: 2, name: CLOSE_MESSAGES["close.hold.question"] });
  const card = heading.closest("section")!;
  expect(within(card).getByRole("button", { name: CLOSE_MESSAGES["close.hold.pause"] })).toBeInTheDocument();
  expect(within(card).getByText(/remind you before it ends/)).toBeInTheDocument();
  const proof = screen.getByRole("heading", { name: CLOSE_MESSAGES["close.proof.heading"] }).closest("section")!;
  expect(proof).not.toContainElement(card);
});

test("ticking and unticking files changes the button and what is asked for", async () => {
  const { sent } = serve();
  const { user } = renderClose();
  const copies = (await screen.findByRole("heading", { name: CLOSE_MESSAGES["close.copies.heading"] })).closest("section")!;
  await within(copies).findAllByRole("checkbox");
  await user.click(within(copies).getByRole("checkbox", { name: /Your invoice and hours/ }));
  expect(within(copies).getByRole("button", { name: "Download 4 files" })).toBeInTheDocument();
  await user.click(within(copies).getByRole("checkbox", { name: /Pages you read/ }));
  await user.click(within(copies).getByRole("checkbox", { name: /How you worked/ }));
  await user.click(within(copies).getByRole("checkbox", { name: /Every version/ }));
  expect(within(copies).getByRole("button", { name: "Download 1 file" })).toBeInTheDocument();
  await user.click(within(copies).getByRole("checkbox", { name: /Every version/ }));
  await user.click(within(copies).getByRole("checkbox", { name: /Your invoice and hours/ }));
  expect(within(copies).getByRole("button", { name: "Download 1 file" })).toBeInTheDocument();
  await user.click(within(copies).getByRole("checkbox", { name: /Every version/ }));
  expect(within(copies).getByRole("button", { name: /^Download/ })).toBeDisabled();
  expect(sent).toEqual([]);
});

test("each file shows how many it holds", async () => {
  serve();
  renderClose();
  const copies = (await screen.findByRole("heading", { name: CLOSE_MESSAGES["close.copies.heading"] })).closest("section")!;
  const reads = await within(copies).findByRole("checkbox", { name: /Pages you read/ });
  expect(reads).toHaveAccessibleDescription("40 items");
});

test("the case bar has no stray dot when the case has no type or date", async () => {
  serve({ item: theCase({ case_type: undefined }) });
  renderClose();
  await screen.findByRole("heading", { level: 1, name: CLOSE_MESSAGES["close.heading.settled"] });
  expect(screen.queryByText(/^\s*·/)).not.toBeInTheDocument();
});

test("the usual setting is shown chosen when none was saved, and cancelling a delete keeps the choice", async () => {
  serve({ item: theCase({ status: "active" }), close: summary({ status: "active", settled_at: null, ever_served: false, retention_policy: null, delete_after: null }) });
  const { user } = renderClose();
  const keep = await screen.findByRole("radio", { name: new RegExp(`${launchPack.retention_years}`) });
  expect(keep).toBeChecked();
  await user.click(screen.getByRole("radio", { name: new RegExp(CLOSE_MESSAGES["close.keep.delete_now"]!) }));
  const dialog = await screen.findByRole("dialog", { name: CLOSE_MESSAGES["close.keep.confirm_title"] });
  await user.click(within(dialog).getByRole("button", { name: CLOSE_MESSAGES["close.keep.confirm_no"] }));
  expect(keep).toBeChecked();
});

test("a settled case is closed with a button named Close case", async () => {
  serve();
  renderClose();
  expect(await screen.findByRole("button", { name: "Close case" })).toBeInTheDocument();
});

// A request held until released, so the busy state can be seen while it runs.
function hold() {
  let release!: () => void;
  const gate = new Promise<void>((r) => { release = r; });
  return { gate, release };
}

test("making the copies shows busy at once and a second click sends one request", async () => {
  serve();
  const { gate, release } = hold();
  let posts = 0;
  server.use(http.post(`/v1/cases/${CASE_A}/export`, async () => {
    posts += 1;
    try { await gate; } finally { /* released */ }
    return json({ job_id: "77777777-7777-4777-8777-777777777777" }, 202);
  }));
  const { user } = renderClose();
  const button = await screen.findByRole("button", { name: "Download 3 files" });
  await user.click(button);
  await waitFor(() => expect(button).toHaveAttribute("aria-busy", "true"));
  expect(button).toBeDisabled();
  await user.click(button);
  release();
  await waitFor(() => expect(posts).toBe(1));
  expect(posts).toBe(1);
});

test("closing the case shows busy while it runs and sends one request", async () => {
  serve({ item: theCase({ status: "served" }), close: summary({ status: "served", settled_at: null, delete_after: null }) });
  const { gate, release } = hold();
  let posts = 0;
  server.use(http.post(`/v1/cases/${CASE_A}/settle`, async () => {
    posts += 1;
    try { await gate; } finally { /* released */ }
    return json(summary());
  }));
  const { user } = renderClose();
  const button = await screen.findByRole("button", { name: CLOSE_MESSAGES["close.close.settle"] });
  await user.click(button);
  await waitFor(() => expect(button).toHaveAttribute("aria-busy", "true"));
  await user.click(button);
  release();
  await waitFor(() => expect(posts).toBe(1));
});

test("choosing how long to keep records disables the choices while it saves, one request", async () => {
  serve();
  const { gate, release } = hold();
  let puts = 0;
  server.use(http.put(`/v1/cases/${CASE_A}/retention`, async () => {
    puts += 1;
    try { await gate; } finally { /* released */ }
    return json(summary({ retention_policy: "return_then_delete" }));
  }));
  const { user } = renderClose();
  const other = await screen.findByRole("radio", { name: new RegExp(CLOSE_MESSAGES["close.keep.return_then_delete_plain"]!) });
  await user.click(other);
  await waitFor(() => expect(other).toBeDisabled());
  release();
  await waitFor(() => expect(other).toBeEnabled());
  expect(puts).toBe(1);
});

test("pausing deletion shows busy on the confirm button and sends one request", async () => {
  serve();
  const { gate, release } = hold();
  let posts = 0;
  server.use(http.post(`/v1/cases/${CASE_A}/legal-holds`, async () => {
    posts += 1;
    try { await gate; } finally { /* released */ }
    return json({ id: "66666666-6666-4666-8666-666666666666", reason: "appeal", until: null, set_by: theCase().named_expert_id, created_at: "2027-07-20T10:00:00Z", released_at: null }, 201);
  }));
  const { user } = renderClose();
  await user.click(await screen.findByRole("button", { name: CLOSE_MESSAGES["close.hold.pause"] }));
  const dialog = await screen.findByRole("dialog", { name: CLOSE_MESSAGES["close.hold.dialog_title"] });
  await user.click(within(dialog).getByRole("radio", { name: CLOSE_MESSAGES["close.hold.reason.appeal"] }));
  const confirm = within(dialog).getByRole("button", { name: CLOSE_MESSAGES["close.hold.confirm"] });
  await user.click(confirm);
  await waitFor(() => expect(confirm).toHaveAttribute("aria-busy", "true"));
  await user.click(confirm);
  release();
  await waitFor(() => expect(posts).toBe(1));
});

test("resuming deletion shows busy and releases once", async () => {
  const holdRow = { id: "66666666-6666-4666-8666-666666666666", reason: "appeal", until: null, set_by: theCase().named_expert_id, created_at: "2027-07-20T10:00:00Z", released_at: null };
  serve({ close: summary({ holds: [holdRow], active_holds: [holdRow], paused_until: null, held: true }) });
  const { gate, release } = hold();
  let posts = 0;
  server.use(http.post(`/v1/cases/${CASE_A}/legal-holds/${holdRow.id}/release`, async () => {
    posts += 1;
    try { await gate; } finally { /* released */ }
    return json({ ...holdRow, released_at: "2027-07-21T10:00:00Z" });
  }));
  const { user } = renderClose();
  const button = await screen.findByRole("button", { name: CLOSE_MESSAGES["close.hold.resume"] });
  await user.click(button);
  await waitFor(() => expect(button).toHaveAttribute("aria-busy", "true"));
  await user.click(button);
  release();
  await waitFor(() => expect(posts).toBe(1));
});

// U-006, U-010: a case that is not ready to close says what it waits for.
for (const status of ["draft", "processing"] as const) {
  const half = () => ({
    item: theCase({ status }),
    close: summary({ status, settled_at: null, ever_served: false, retention_policy: null, delete_after: null }),
  });

  test(`a ${status} case says what it is waiting for, with no decisions to make, and passes axe`, async () => {
    serve(half());
    const { container } = renderClose();
    expect(await screen.findByRole("heading", { level: 1, name: CLOSE_MESSAGES[`close.heading.${status}`] })).toBeInTheDocument();
    expect(screen.getByText(CLOSE_MESSAGES[`close.intro.${status}`]!)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: CLOSE_MESSAGES[`close.wait.${status}`] })).toHaveAttribute(
      "href", `/cases/${CASE_A}/${status === "draft" ? "home" : "preparing"}`);
    expect(screen.getByText(new RegExp(CLOSE_MESSAGES[`close.status.${status}`]!))).toBeInTheDocument();
    for (const gone of ["copies.heading", "keep.heading", "proof.heading", "hold.question"]) {
      expect(screen.queryByRole("heading", { name: CLOSE_MESSAGES[`close.${gone}`] })).not.toBeInTheDocument();
    }
    expect(await axeViolations(container)).toEqual([]);
  });

  test(`a ${status} case can be deleted, after asking first`, async () => {
    const { sent } = serve(half());
    const { user } = renderClose();
    await user.click(await screen.findByRole("button", { name: CLOSE_MESSAGES["close.drop.button"] }));
    const dialog = await screen.findByRole("dialog", { name: CLOSE_MESSAGES["close.keep.confirm_title"] });
    expect(sent).toEqual([]);
    await user.click(within(dialog).getByRole("button", { name: CLOSE_MESSAGES["close.keep.confirm_yes"] }));
    await waitFor(() => expect(sent).toContainEqual({ method: "PUT", path: `/v1/cases/${CASE_A}/retention`, body: { policy: "delete_now" } }));
  });
}

test("deleting a half-made case asks for a fresh check of who you are", async () => {
  serve({ item: theCase({ status: "draft" }), close: summary({ status: "draft", settled_at: null, ever_served: false }) });
  server.use(http.put(`/v1/cases/${CASE_A}/retention`, () => apiError(403, "step_up_required")));
  const { user } = renderClose();
  await user.click(await screen.findByRole("button", { name: CLOSE_MESSAGES["close.drop.button"] }));
  await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: CLOSE_MESSAGES["close.keep.confirm_yes"] }));
  expect(await screen.findByRole("dialog", { name: t("step_up.title") })).toBeInTheDocument();
});

test("an administrator is told why a half-made case cannot be closed, with no delete button", async () => {
  serve({ item: theCase({ status: "draft", allowed_actions: ADMIN_ACTIONS }), close: summary({ status: "draft", settled_at: null, ever_served: false }) });
  renderClose();
  expect(await screen.findByText(CLOSE_MESSAGES["close.intro.draft"]!)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: CLOSE_MESSAGES["close.drop.button"] })).not.toBeInTheDocument();
});

test("a half-made case on hold says why it cannot be deleted and lets deletion resume", async () => {
  const hold = { id: "66666666-6666-4666-8666-666666666666", reason: "appeal", until: null, set_by: theCase().named_expert_id, created_at: "2027-07-20T10:00:00Z", released_at: null };
  serve({ item: theCase({ status: "draft" }), close: summary({ status: "draft", settled_at: null, ever_served: false, held: true, holds: [hold], active_holds: [hold] }) });
  renderClose();
  expect(await screen.findByText(CLOSE_MESSAGES["close.keep.delete_now_held"]!)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: CLOSE_MESSAGES["close.hold.resume"] })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: CLOSE_MESSAGES["close.drop.button"] })).not.toBeInTheDocument();
});

test("the header names the case type as its pack does", async () => {
  serve();
  renderClose();
  expect(await screen.findByText(new RegExp("a pack name"))).toBeInTheDocument();
});

// A-20: before the code is asked, the screen says what will be deleted and why the code is needed.
test("deleting an empty draft says what goes and why the phone code is asked, before asking it", async () => {
  const { sent } = serve({ item: theCase({ status: "draft" }), close: summary({ status: "draft", settled_at: null, ever_served: false }) });
  const { user } = renderClose();
  await user.click(await screen.findByRole("button", { name: CLOSE_MESSAGES["close.drop.button"] }));
  const dialog = await screen.findByRole("dialog", { name: CLOSE_MESSAGES["close.keep.confirm_title"] });
  expect(within(dialog).getByText(/Everything on this case is deleted/)).toBeInTheDocument();
  expect(within(dialog).getByText(/code from your phone.*because deleting can't be undone/)).toBeInTheDocument();
  expect(screen.queryByRole("dialog", { name: t("step_up.title") })).not.toBeInTheDocument();
  expect(sent).toEqual([]);
});

// N-046: an unserved case says so, and offers only what makes sense there.
const unsent = (over: Partial<Schemas["Case"]> = {}) => ({
  item: theCase({ status: "active", ...over }),
  close: summary({ status: "active", settled_at: null, ever_served: false, retention_policy: null, delete_after: null }),
});
const noReports = () =>
  server.use(http.get(`/v1/cases/${CASE_A}/export/files`, () =>
    json({ files: [
      { kind: "reports", count: 0, selected: true }, { kind: "method", count: 5, selected: true },
      { kind: "reads", count: 40, selected: true }, { kind: "invoice", count: 1, selected: false },
    ] })));

test("a case with no served report says so, and offers no report copies", async () => {
  serve(unsent());
  noReports();
  const { container } = renderClose();
  expect(await screen.findByText("No report has been served on this case. If the case has ended without one, you can still close it here.")).toBeInTheDocument();
  const copies = screen.getByRole("heading", { name: CLOSE_MESSAGES["close.copies.heading"] }).closest("section")!;
  await within(copies).findByRole("checkbox", { name: /Pages you read/ });
  expect(within(copies).queryByRole("checkbox", { name: /Every version of your report/ })).not.toBeInTheDocument();
  expect(within(copies).getByRole("button", { name: "Download 2 files" })).toBeInTheDocument();
  expect(screen.getByText("Kept by you: only the copies you download")).toBeInTheDocument();
  expect(screen.queryByText(/report and logs/)).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: CLOSE_MESSAGES["close.close.settle"] })).toBeInTheDocument();
  expect(await axeViolations(container)).toEqual([]);
});

test("an administrator on an unserved case is told no report was served, with no talk of closing", async () => {
  serve(unsent({ allowed_actions: ADMIN_ACTIONS }));
  renderClose();
  expect(await screen.findByText("No report has been served on this case.")).toBeInTheDocument();
});

test("an unserved case with drafts keeps the report copies on offer", async () => {
  serve(unsent());
  renderClose();
  expect(await screen.findByRole("checkbox", { name: /Every version of your report/ })).toBeInTheDocument();
});

test("a served case says nothing about a missing report", async () => {
  serve();
  renderClose();
  await screen.findByRole("checkbox", { name: /Every version of your report/ });
  expect(screen.queryByText(/No report has been served/)).not.toBeInTheDocument();
});

// R-12: no email is sent when the records are ready, so the screen must not promise one.
test("a case still being prepared says this page will show when the records are ready, and promises no email", async () => {
  serve({ item: theCase({ status: "processing" }), close: summary({ status: "processing", settled_at: null, ever_served: false }) });
  renderClose();
  expect(await screen.findByText("You can close this case once the records are ready. This page will show when they are.")).toBeInTheDocument();
  expect(screen.queryByText(/email/i)).not.toBeInTheDocument();
});

test("the case bar marks closing, and offers the court screens only once a report was served (N-046)", async () => {
  registerScreen("after_serving", ({ caseId }) => `/cases/${caseId}/after-serving`);
  registerScreen("written_questions", ({ caseId }) => `/cases/${caseId}/questions`);
  const pack = { ...launchPack, workflow_steps: [{ key: "court", screens: ["after_serving", "written_questions", "close"] }] };
  const tabs = async (served: boolean) => {
    serve({ pack, item: theCase({ status: "active", ever_served: served }), close: summary({ status: "active", ever_served: served }) });
    const { unmount } = renderClose();
    const row = await screen.findByRole("navigation", { name: t("ui.case_header.screens") });
    const links = within(row).getAllByRole("link");
    const found = links.map((a) => [a.getAttribute("href"), a.getAttribute("aria-current")]);
    unmount();
    return found;
  };
  const landing = [`/cases/${CASE_A}/after-serving`, null];
  const close = [`/cases/${CASE_A}/close`, "page"];
  expect(await tabs(false)).toEqual([landing, close]);
  expect(await tabs(true)).toEqual([landing, [`/cases/${CASE_A}/questions`, null], close]);
});
