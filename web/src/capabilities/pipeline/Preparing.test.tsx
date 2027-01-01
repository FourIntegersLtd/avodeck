// Screen 07, Preparing your bundle: follows the case's latest processing job over the job's event
// stream, shows each step, and opens screen 08 when the bundle is ready. Runs under both pack sets.
import { act, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { registerScreen } from "../../foundation/lib/screens";
import { apiError, http, json, server, signedIn } from "../../test/api";
import { fixturePack, launchPack } from "../../test/fixtures";
import { axeViolations, renderAt } from "../../test/render";
import { CASE_ID, JOB, NEXT_JOB, processingJob, summary, theCase, VIEWER_ACTIONS, missingList } from "./testData";
import type { Schemas } from "../../foundation/platform-client";

class FakeEventSource {
  static all: FakeEventSource[] = [];
  onmessage: ((e: MessageEvent) => void) | null = null;
  onerror: ((e: Event) => void) | null = null;
  readyState = 1;
  closed = false;
  private listeners: Array<(e: MessageEvent) => void> = [];
  constructor(
    public url: string,
    public init?: { withCredentials?: boolean },
  ) {
    FakeEventSource.all.push(this);
  }
  addEventListener(type: string, fn: (e: MessageEvent) => void) {
    if (type === "message") this.listeners.push(fn);
  }
  removeEventListener() {}
  close() {
    this.closed = true;
  }
  /** One job's update, sent the way the case stream sends it: the case's whole job list. */
  emit(data: object) {
    const base = { id: JOB, kind: "process_bundle", status: "running", step: "sort", pct: 48, eta_seconds: 220, step_done: null, step_total: null, error_code: null };
    const jobs = [{ ...base, ...data }];
    const e = new MessageEvent("message", { data: JSON.stringify({ jobs }) });
    this.onmessage?.(e);
    this.listeners.forEach((fn) => fn(e));
  }
}

const latest = () => FakeEventSource.all[FakeEventSource.all.length - 1]!;

beforeEach(() => {
  FakeEventSource.all = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => vi.unstubAllGlobals());

const PATH = `/cases/${CASE_ID}/preparing`;

function mockCase(pack: Schemas["CasePack"], opts: { job?: Schemas["ProcessingJob"] | null; item?: Schemas["Case"]; files?: number } = {}) {
  signedIn({ pack });
  const files = opts.files ?? 3;
  const docs = Array.from({ length: files }, (_, i) => ({ id: `d${i}`, kind: "records", filename: `f${i}.pdf`, pages: 40, first_page_no: null, last_page_no: null, received_on: null, obtained_how: null, bundle_version: 1 }));
  server.use(
    http.get(`/v1/cases/${CASE_ID}`, () => json(opts.item ?? theCase())),
    http.get(`/v1/cases/${CASE_ID}/process`, () => json({ job: opts.job === undefined ? processingJob() : opts.job })),
    http.get(`/v1/cases/${CASE_ID}/bundle/summary`, () =>
      json(summary(pack, { pages: 120, documents: docs as unknown as Schemas["BundleSummary"]["documents"], quarantine_suggestions: [], foreign_language: [] })),
    ),
    http.get(`/v1/cases/${CASE_ID}/missing-items`, () => json(missingList([]))),
  );
}

const stepRow = (name: string) => screen.getByText(name).closest("li")!;

describe.each([
  { name: "launch packs", pack: launchPack },
  { name: "fixture packs", pack: fixturePack },
])("Preparing under the $name", ({ pack }) => {
  test("shows the size, time left and each step, following the job's event stream", async () => {
    mockCase(pack);
    const { container } = renderAt(PATH);
    expect(await screen.findByRole("heading", { level: 1, name: "Preparing your bundle" })).toBeVisible();
    expect(await screen.findByText("120 pages of records from 3 files. About 4 minutes left.")).toBeVisible();
    await waitFor(() => expect(FakeEventSource.all.length).toBe(1));
    expect(latest().url).toMatch(new RegExp(`/v1/cases/${CASE_ID}/events$`));
    expect(latest().init?.withCredentials).toBe(true);
    expect(within(stepRow("Splitting into pages")).getByText("Done")).toBeInTheDocument();
    expect(within(stepRow("Reading every page")).getByText("Done")).toBeInTheDocument();
    const sorting = stepRow("Sorting by where each page came from");
    expect(within(sorting).getByText("Doing this now")).toBeInTheDocument();
    expect(within(sorting).getByRole("progressbar")).toHaveAttribute("aria-valuenow", "48");
    expect(within(stepRow("Setting aside copies of the same page")).getByText("Not started yet")).toBeInTheDocument();
    expect(within(stepRow("Checking what looks missing")).getByText("Not started yet")).toBeInTheDocument();
    expect(screen.getByText("Your original files are kept exactly as you sent them.")).toBeVisible();
    expect(screen.getByText("You can close this window. When you come back, this page will show when your bundle is ready.")).toBeVisible();
    expect(await axeViolations(container)).toEqual([]);
  });

  test("the pack step that holds this screen is the current step", async () => {
    mockCase(pack);
    renderAt(PATH);
    await screen.findByText("Splitting into pages");
    const steps = pack.workflow_steps as Array<{ key: string; screens?: string[] }>;
    const index = steps.findIndex((s) => s.screens?.includes("preparing"));
    const items = screen.getAllByRole("listitem").filter((li) => li.classList.contains("av-step"));
    expect(items[index]).toHaveAttribute("aria-current", "step");
  });

  test("an event moves the steps on and updates the time left", async () => {
    mockCase(pack);
    renderAt(PATH);
    await waitFor(() => expect(FakeEventSource.all.length).toBe(1));
    act(() => latest().emit({ status: "running", step: "duplicates", pct: 60, eta_seconds: 50, error_code: null }));
    expect(await screen.findByText("120 pages of records from 3 files. About a minute left.")).toBeVisible();
    expect(within(stepRow("Sorting by where each page came from")).getByText("Done")).toBeInTheDocument();
    expect(within(stepRow("Setting aside copies of the same page")).getByText("Doing this now")).toBeInTheDocument();
  });

  test("when the job is done, it opens Your bundle is ready", async () => {
    mockCase(pack);
    const { router } = renderAt(PATH);
    await waitFor(() => expect(FakeEventSource.all.length).toBe(1));
    server.use(http.get(`/v1/cases/${CASE_ID}/process`, () => json({ job: processingJob({ status: "done", step: "missing", pct: 100, eta_seconds: 0 }) })));
    act(() => latest().emit({ status: "done", step: "missing", pct: 100, eta_seconds: 0, error_code: null }));
    await waitFor(() => expect(router.state.location.pathname).toBe(`/cases/${CASE_ID}/bundle`));
    expect(latest().closed).toBe(true);
  });

  test("when the upload check finishes, it follows the processing job that comes next", async () => {
    mockCase(pack, { job: processingJob({ kind: "scan_document", step: "scan", pct: 10, eta_seconds: null }) });
    const { router } = renderAt(PATH);
    await waitFor(() => expect(FakeEventSource.all.length).toBe(1));
    expect(within(stepRow("Splitting into pages")).getByText("Not started yet")).toBeInTheDocument();
    server.use(http.get(`/v1/cases/${CASE_ID}/process`, () => json({ job: processingJob({ id: NEXT_JOB, status: "queued", step: null, pct: 0, eta_seconds: null }) })));
    act(() => latest().emit({ status: "done", step: "scan", pct: 100, eta_seconds: 0, error_code: null }));
    expect(await screen.findByText(/Waiting to start/)).toBeVisible();
    // the next job's progress arrives on the same case stream
    act(() => latest().emit({ id: NEXT_JOB, status: "running", step: "ocr", pct: 20, step_done: 30, step_total: 120 }));
    expect(await screen.findByText("30 of 120")).toBeVisible();
    expect(FakeEventSource.all.filter((s) => !s.closed)).toHaveLength(1);
    expect(router.state.location.pathname).toBe(PATH);
  });

  test("a job that is already done opens Your bundle is ready straight away", async () => {
    mockCase(pack, { job: processingJob({ status: "done", step: "missing", pct: 100, eta_seconds: 0 }) });
    const { router } = renderAt(PATH);
    await waitFor(() => expect(router.state.location.pathname).toBe(`/cases/${CASE_ID}/bundle`));
  });

  test("with nothing started, the expert can start preparing", async () => {
    mockCase(pack, { job: null });
    let started = 0;
    server.use(
      http.post(`/v1/cases/${CASE_ID}/process`, () => {
        started += 1;
        return json({ job_id: JOB }, 202);
      }),
    );
    const { user, container } = renderAt(PATH);
    const start = await screen.findByRole("button", { name: "Start preparing" });
    expect(await axeViolations(container)).toEqual([]);
    await user.click(start);
    await waitFor(() => expect(FakeEventSource.all.length).toBe(1));
    expect(started).toBe(1);
    expect(latest().url).toMatch(new RegExp(`/v1/cases/${CASE_ID}/events$`));
  });

  test("Stop preparing cancels the job and offers to start again", async () => {
    mockCase(pack);
    let cancelled = 0;
    server.use(
      http.post(`/v1/cases/${CASE_ID}/process/cancel`, () => {
        cancelled += 1;
        return json({ cancelled: 1 }, 202);
      }),
    );
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: "Stop preparing" }));
    expect(await screen.findByText("Preparing has stopped. Your files are kept.")).toBeVisible();
    expect(cancelled).toBe(1);
    expect(screen.getByRole("button", { name: "Start preparing" })).toBeVisible();
    expect(latest().closed).toBe(true);
  });

  test("someone who cannot add records sees the progress but no Stop or Start", async () => {
    mockCase(pack, { item: theCase({ allowed_actions: VIEWER_ACTIONS }) });
    renderAt(PATH);
    await screen.findByText("Splitting into pages");
    expect(screen.queryByRole("button", { name: "Stop preparing" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Start preparing" })).toBeNull();
  });

  test("a queued job says it is waiting to start, with a spinner, not 'Not started yet' for every step", async () => {
    const updated_at = new Date(Date.now() - 2 * 60_000).toISOString();
    mockCase(pack, { job: processingJob({ status: "queued", step: null, pct: 40, eta_seconds: null, updated_at }) });
    renderAt(PATH);
    expect(await screen.findByText(/Waiting to start/)).toBeVisible();
    expect(screen.getByText("Last change 2 minutes ago.")).toBeVisible();
    expect(screen.queryAllByText("Not started yet")).toHaveLength(0);
    expect(screen.queryByText(/Nothing has changed/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  });

  test("a job that has not changed for a long while says so plainly and offers to try again", async () => {
    const updated_at = new Date(Date.now() - 12 * 60_000).toISOString();
    mockCase(pack, { job: processingJob({ status: "queued", step: null, pct: 40, eta_seconds: null, updated_at }) });
    renderAt(PATH);
    expect(await screen.findByText("Nothing has changed for 12 minutes. If it stays like this, try again.")).toBeVisible();
    expect(screen.getByRole("button", { name: "Try again" })).toBeVisible();
  });

  test("Try again on a long-quiet job says plainly when nothing could be restarted", async () => {
    const updated_at = new Date(Date.now() - 12 * 60_000).toISOString();
    mockCase(pack, { job: processingJob({ status: "running", step: "sort", pct: 40, updated_at }) });
    server.use(http.post(`/v1/cases/${CASE_ID}/process/retry`, () => json({ requeued: 0, blocked: true })));
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Your bundle is still being worked on, so there was nothing to restart. You can leave this page and come back later. It will show when your bundle is ready.")).toBeVisible();
  });

  test("Try again past the retry limit says plainly to contact support, never the API's own text", async () => {
    const updated_at = new Date(Date.now() - 12 * 60_000).toISOString();
    mockCase(pack, { job: processingJob({ status: "running", step: "sort", pct: 40, updated_at }) });
    server.use(http.post(`/v1/cases/${CASE_ID}/process/retry`, () => apiError(409, "retry_limit")));
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: "Try again" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("We have tried this several times and it has not worked. Your files and work are safe. Please contact support");
    expect(alert).not.toHaveTextContent("API text");
  });

  test("a step that counts pages shows 'X of Y' while it runs", async () => {
    mockCase(pack, { job: processingJob({ status: "running", step: "ocr", pct: 33, step_done: 140, step_total: 900, updated_at: new Date().toISOString() }) });
    renderAt(PATH);
    const reading = await screen.findByText("Reading every page");
    expect(within(reading.closest("li")!).getByText("140 of 900")).toBeVisible();
  });

  test("the page count of the current step follows the stream live, with no refresh", async () => {
    mockCase(pack, { job: processingJob({ status: "running", step: "ocr", pct: 33, step_done: 140, step_total: 900, updated_at: new Date().toISOString() }) });
    renderAt(PATH);
    const reading = await screen.findByText("Reading every page");
    expect(within(reading.closest("li")!).getByText("140 of 900")).toBeVisible();
    act(() => latest().emit({ status: "running", step: "ocr", pct: 40, eta_seconds: 90, step_done: 275, step_total: 882, error_code: null }));
    expect(await within(reading.closest("li")!).findByText("275 of 882")).toBeVisible();
  });

  test("a job moving from waiting to running, and on to its next step, shows at once, and the page total is looked up again", async () => {
    mockCase(pack, { job: processingJob({ status: "queued", step: null, pct: 0, eta_seconds: null, updated_at: new Date().toISOString() }) });
    let looked = 0;
    server.use(
      http.get(`/v1/cases/${CASE_ID}/bundle/summary`, () => {
        looked += 1;
        return json(summary(pack, { pages: looked > 1 ? 120 : 0, documents: [{ id: "d0", kind: "records", filename: "f.pdf", pages: 40, first_page_no: null, last_page_no: null, received_on: null, obtained_how: null, bundle_version: 1 }] as unknown as Schemas["BundleSummary"]["documents"], quarantine_suggestions: [], foreign_language: [] }));
      }),
    );
    renderAt(PATH);
    expect(await screen.findByText(/Waiting to start/)).toBeVisible();
    await waitFor(() => expect(FakeEventSource.all.length).toBe(1));
    act(() => latest().emit({ status: "running", step: "split", pct: 5, eta_seconds: 300, step_done: 10, step_total: 120, error_code: null }));
    expect(await screen.findByText("10 of 120")).toBeVisible();
    act(() => latest().emit({ status: "running", step: "ocr", pct: 30, eta_seconds: 200, step_done: 0, step_total: 120, error_code: null }));
    await waitFor(() => expect(looked).toBeGreaterThan(1));
    expect(await screen.findByText("120 pages of records from 1 file. About 4 minutes left.")).toBeVisible();
  });

  test("a failed job says so in plain words and offers to try again", async () => {
    mockCase(pack);
    let retried = 0;
    server.use(http.post(`/v1/cases/${CASE_ID}/process/retry`, () => { retried += 1; return json({ requeued: 1 }); }));
    const { user } = renderAt(PATH);
    await waitFor(() => expect(FakeEventSource.all.length).toBe(1));
    server.use(http.get(`/v1/cases/${CASE_ID}/process`, () => json({ job: processingJob({ id: NEXT_JOB, status: "queued", step: null, pct: 0, eta_seconds: null }) })));
    act(() => latest().emit({ status: "failed", step: "ocr", pct: 35, eta_seconds: null, error_code: "ocr_failed" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Something went wrong while preparing your bundle. Your files are kept.");
    expect(alert).not.toHaveTextContent("ocr_failed");
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(retried).toBe(1);
    expect(await screen.findByText(/Waiting to start/)).toBeVisible();
    act(() => latest().emit({ id: NEXT_JOB, status: "running", step: "ocr", pct: 20, step_done: 30, step_total: 120 }));
    expect(await screen.findByText("30 of 120")).toBeVisible();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  });

  test.each(["service_busy", "model_unavailable", "key_service_unreachable"])(
    "a paused job (%s) says Avodeck is looking into it and gives a reference to read out",
    async (reason) => {
      mockCase(pack, { job: processingJob({ status: "paused", error_code: reason }) });
      renderAt(PATH);
      expect(await screen.findByText("Avodeck is looking into this. You don't need to do anything.")).toBeVisible();
      expect(screen.getByText("If you phone us, please read out this reference:")).toBeVisible();
      expect(screen.getByText("Case 4444 4444")).toBeVisible();
      expect(screen.getByText("Job 7777 7777")).toBeVisible();
      expect(screen.queryByText(/try again in a little while/)).toBeNull();
      expect(screen.queryByText(reason)).toBeNull();
      expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    },
  );

  test("a job stopped before it finished says so, and starts again only when the person asks", async () => {
    mockCase(pack, { job: processingJob({ status: "paused", error_code: "cancelled" }) });
    let started = 0;
    server.use(
      http.post(`/v1/cases/${CASE_ID}/process`, () => {
        started += 1;
        return json({ job_id: NEXT_JOB }, 202);
      }),
    );
    const { container, user } = renderAt(PATH);
    expect(await screen.findByText("Preparing has stopped. Your files are kept.")).toBeVisible();
    expect(screen.queryByText("Avodeck is looking into this. You don't need to do anything.")).toBeNull();
    expect(screen.queryByRole("list", { name: "Steps" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Stop preparing" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    expect(await axeViolations(container)).toEqual([]);
    expect(started).toBe(0);
    await user.click(screen.getByRole("button", { name: "Start preparing" }));
    expect(started).toBe(1);
    expect(await screen.findByText(/Waiting to start/)).toBeVisible();
    expect(screen.queryByText("Preparing has stopped. Your files are kept.")).toBeNull();
  });

  test("a stop that arrives on the job's stream is shown, with Start preparing", async () => {
    mockCase(pack);
    renderAt(PATH);
    await waitFor(() => expect(FakeEventSource.all.length).toBe(1));
    act(() => latest().emit({ status: "paused", error_code: "cancelled" }));
    expect(await screen.findByText("Preparing has stopped. Your files are kept.")).toBeVisible();
    expect(screen.getByRole("button", { name: "Start preparing" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "Stop preparing" })).toBeNull();
  });

  test("a case at its processing limit says preparing stopped and that support must start it", async () => {
    mockCase(pack, { job: processingJob({ status: "paused", error_code: "cost_guard" }) });
    const { container } = renderAt(PATH);
    expect(
      await screen.findByText("Preparing has stopped because this case has reached its processing limit. Your files are kept."),
    ).toBeVisible();
    expect(screen.getByText("Please contact support. They need to start it again.")).toBeVisible();
    expect(screen.getByText("Case 4444 4444")).toBeVisible();
    expect(screen.getByText("Job 7777 7777")).toBeVisible();
    expect(screen.queryByText("cost_guard")).toBeNull();
    expect(screen.queryByText("Avodeck is looking into this. You don't need to do anything.")).toBeNull();
    expect(screen.queryByRole("list", { name: "Steps" })).toBeNull();
    for (const name of ["Try again", "Start preparing", "Stop preparing"]) {
      expect(screen.queryByRole("button", { name })).toBeNull();
    }
    expect(await axeViolations(container)).toEqual([]);
  });

  test("files Avodeck cannot read are listed, and the questions screen is offered when it exists", async () => {
    registerScreen("questions", ({ caseId }) => `/cases/${caseId}/questions`);
    mockCase(pack);
    renderAt(PATH);
    expect(await screen.findByText("1 voice recording was kept as it is. Avodeck can't read recordings, so it's listed for you.")).toBeVisible();
    expect(screen.getByRole("link", { name: "Meanwhile, check what you've been asked" })).toHaveAttribute("href", `/cases/${CASE_ID}/questions`);
  });

  test("a case that cannot be loaded shows the shared error", async () => {
    signedIn({ pack });
    server.use(
      http.get(`/v1/cases/${CASE_ID}`, () => json(theCase())),
      http.get(`/v1/cases/${CASE_ID}/process`, () => apiError(500, "server_error")),
      http.get(`/v1/cases/${CASE_ID}/bundle/summary`, () => apiError(500, "server_error")),
    );
    renderAt(PATH);
    expect(await screen.findByRole("button", { name: "Try again" })).toBeVisible();
  });

  test("the step being done shows its own count, and Stop is a quiet button", async () => {
    mockCase(pack, { job: processingJob({ step_done: 840, step_total: 1268 }) });
    renderAt(PATH);
    expect(await screen.findByText("840 of 1,268")).toBeVisible();
    expect(screen.getByText(/1 voice recording was kept as it is/)).toBeVisible();
    expect(screen.getByRole("button", { name: "Stop preparing" })).toHaveClass("av-button--quiet");
    expect(screen.queryByRole("button", { name: "More" })).toBeNull();
  });

  test("shows the picture, a count beside each finished step, and a lock on the note about original files", async () => {
    mockCase(pack, { job: processingJob({ step_done: 840, step_total: 1268 }) });
    const { container } = renderAt(PATH);
    expect(await screen.findByRole("img", { name: "Pages being sorted" })).toBeVisible();
    expect(within(stepRow("Splitting into pages")).getByText("120")).toHaveClass("av-mono");
    expect(within(stepRow("Reading every page")).getByText("120")).toHaveClass("av-mono");
    expect(within(stepRow("Setting aside copies of the same page")).queryByText("120")).toBeNull();
    expect(screen.getByText("Your original files are kept exactly as you sent them.").querySelector("svg")).not.toBeNull();
    expect(container.querySelector(".pl-preparing")).not.toBeNull();
  });
});

describe("Preparing, one count for everything (U-057)", () => {
  const unnumbered = () =>
    server.use(
      http.get(`/v1/cases/${CASE_ID}/bundle/summary`, () =>
        json(summary(launchPack, { pages: 0, documents: [{ id: "d0", kind: "records", filename: "f.pdf", pages: null, first_page_no: null, last_page_no: null, received_on: null, obtained_how: null, bundle_version: 1 }] as unknown as Schemas["BundleSummary"]["documents"], quarantine_suggestions: [], foreign_language: [] })),
      ),
    );

  test("before pages are numbered it counts the files, never '0 pages'", async () => {
    mockCase(launchPack, { job: processingJob({ step: "split", eta_seconds: null }) });
    unnumbered();
    renderAt(PATH);
    expect(await screen.findByText("1 file of records.")).toBeVisible();
    expect(screen.queryByText(/0 pages/)).toBeNull();
  });

  test("the pages the job is counting are the pages shown, and the bar draws the same figure", async () => {
    mockCase(launchPack, { job: processingJob({ step: "ocr", pct: 42, eta_seconds: null, step_done: 6, step_total: 39 }) });
    unnumbered();
    renderAt(PATH);
    expect(await screen.findByText("39 pages of records from 1 file.")).toBeVisible();
    const bar = within(stepRow("Reading every page")).getByRole("progressbar");
    expect(bar).toHaveAttribute("aria-valuenow", "6");
    expect(bar).toHaveAttribute("aria-valuemax", "39");
  });

  test("the picture carries no tick while the work is still running", async () => {
    mockCase(launchPack);
    const { container } = renderAt(PATH);
    await screen.findByRole("img", { name: "Pages being sorted" });
    expect(container.querySelector(".pl-picture__tick")).toBeNull();
  });
});

describe("Preparing, the reasons the API gives", () => {
  test("when processing is paused, Start preparing says your work is safe and to try again later", async () => {
    mockCase(launchPack, { job: null });
    server.use(http.post(`/v1/cases/${CASE_ID}/process`, () => apiError(503, "processing_paused")));
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: "Start preparing" }));
    expect(await screen.findByText("Preparing is paused for the moment. Your files and work are safe. Please try again in a little while.")).toBeVisible();
  });
});

describe("Preparing, what is said stays true while time passes (N-020)", () => {
  beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }));
  afterEach(() => vi.useRealTimers());
  const wait = (seconds: number) => act(() => vi.advanceTimersByTimeAsync(seconds * 1000));
  const running = (over: Partial<Schemas["ProcessingJob"]> = {}) => processingJob({ status: "running", step: "sort", updated_at: new Date().toISOString(), ...over });

  test("the pages are counted as records, and other files are counted apart", async () => {
    mockCase(launchPack, { job: running({ eta_seconds: 220 }) });
    const doc = (id: string, kind: string) => ({ id, kind, filename: `${id}.pdf`, pages: kind === "records" ? 31 : null, first_page_no: null, last_page_no: null, received_on: null, obtained_how: null, bundle_version: 1 });
    server.use(http.get(`/v1/cases/${CASE_ID}/bundle/summary`, () => json(summary(launchPack, { pages: 31, documents: [doc("a", "records"), doc("b", "letter")] as unknown as Schemas["BundleSummary"]["documents"], quarantine_suggestions: [], foreign_language: [] }))));
    renderAt(PATH);
    expect(await screen.findByText("31 pages of records from 1 file. 1 other file is not in that count. About 4 minutes left.")).toBeVisible();
  });

  test("the time since the last change keeps moving", async () => {
    mockCase(launchPack, { job: running() });
    renderAt(PATH);
    expect(await screen.findByText("Last change just now.")).toBeVisible();
    await wait(20);
    expect(screen.getByText("Last change 20 seconds ago.")).toBeVisible();
  });

  test("an estimate never stays on the same number: a minute, then nearly done, then longer than we thought", async () => {
    mockCase(launchPack, { job: running({ eta_seconds: 55 }) });
    renderAt(PATH);
    expect(await screen.findByText(/About a minute left\./)).toBeVisible();
    await wait(45);
    expect(screen.getByText(/Nearly done\./)).toBeVisible();
    expect(screen.queryByText(/minute left/)).toBeNull();
    await wait(90);
    expect(screen.getByText(/This is taking a little longer than we thought\./)).toBeVisible();
    expect(screen.queryByText(/Nearly done/)).toBeNull();
  });

  test("before there is an estimate, it says so and where to look", async () => {
    mockCase(launchPack, { job: running({ step: "split", eta_seconds: null }) });
    renderAt(PATH);
    expect(await screen.findByText("We can't tell how long is left yet. The steps below show how far we've got.")).toBeVisible();
  });
});
