// Screen 07, Preparing your bundle. It follows the case's latest processing job (GET /process) over
// the job's event stream and opens screen 08 when the bundle is ready. The server decides everything;
// this screen only shows the job's step, progress and time left.
import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useCaseFrame } from "../../foundation/lib/caseFrame";
import { errorMessage } from "../../foundation/lib/errors";
import { screenPath } from "../../foundation/lib/screens";
import { useJob } from "../../foundation/lib/sse";
import { useResource } from "../../foundation/lib/useResource";
import { api, unwrap, type Schemas } from "../../foundation/platform-client";
import { Button, LoadError, Loading, Notice, ProgressBar, Spinner, TextLink } from "../../foundation/ui";
import { can, casePath } from "./data";
import { LockIcon, PagesPicture } from "./icons";
import { w, wn } from "./words";

const STEPS = ["split", "ocr", "sort", "duplicates", "missing"] as const;
const SCAN = "scan_document";
// These only compare pages and work out what is still to read: they have no steps to list.
const NO_STEPS = new Set(["compare_copies", "reconcile_review"]);
// The steps that handle every page, so a finished one shows the bundle's page count.
const COUNTED = new Set(["split", "ocr"]);
const STUCK_MINUTES = 10; // no change for this long: say so plainly and offer to try again
const TICK_MS = 5_000;

type Job = Schemas["ProcessingJob"];
type Update = Partial<Pick<Job, "status" | "step" | "pct" | "eta_seconds" | "error_code" | "step_done" | "step_total">>;

const finished = (status: string | undefined) => status === "done" || status === "failed" || status === "cancelled";

// Stopped by a person: the job ends `paused` and waits for one, so the screen is the stopped one, with Start.
const stoppedByPerson = (j: { status?: string; error_code?: string | null }) => j.status === "paused" && j.error_code === "cancelled";

// A short, readable form of an id to read out on the phone: its first eight characters in two groups.
const shortRef = (id: string) => id.replace(/-/g, "").slice(0, 8).toUpperCase().replace(/(.{4})(.{4})/, "$1 $2");

const OWN = { processing_paused: "pipeline.preparing.err.paused", conflict: "pipeline.preparing.err.conflict", retry_limit: "pipeline.preparing.err.retry_limit" };

export function Preparing() {
  const { item, pack } = useCaseFrame();
  const caseId = item.id;
  const navigate = useNavigate();
  const info = useResource(() => unwrap(api.GET("/v1/cases/{case_id}/bundle/summary", casePath(caseId))), [caseId], { cache: "pipeline/Preparing#Preparing:info" });
  const [job, setJob] = useState<Job | null | undefined>(undefined);
  const [loadFailed, setLoadFailed] = useState(false);
  const [stopped, setStopped] = useState(false);
  const [busy, setBusy] = useState(false);
  const [nothingRestarted, setNothingRestarted] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const uploads = can(item, "case.upload");
  // When the server's current estimate arrived, so that it can count down between updates.
  const estimate = useRef({ seconds: null as number | null, at: 0 });
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), TICK_MS); // clock, not data
    return () => window.clearInterval(id);
  }, []);

  const check = useCallback(async () => {
    const { job: latest } = await unwrap(api.GET("/v1/cases/{case_id}/process", casePath(caseId)));
    if (latest && latest.status === "done" && latest.kind !== SCAN) {
      navigate(`/cases/${caseId}/bundle`, { replace: true });
    } else if (stoppedByPerson(latest ?? {})) {
      setStopped(true);
      setJob(null);
    } else if (!latest || latest.status === "done" || latest.status === "cancelled") {
      setJob(null);
    } else {
      setJob(latest);
    }
  }, [caseId, navigate]);

  // The step last seen, starting from the job as first read, so that the first move also asks for the page total.
  const lastStep = useRef<string | null | undefined>(undefined);
  if (lastStep.current === undefined && job) lastStep.current = job.step;
  const onUpdate = (update: Update) => {
    // The page total can be unknown until splitting is done: ask for it again when a step moves on.
    if (update.step !== undefined && lastStep.current !== undefined && update.step !== lastStep.current) info.reload();
    if (update.step !== undefined) lastStep.current = update.step;
    if (stoppedByPerson(update)) {
      setStopped(true);
      setJob(null);
      return;
    }
    setJob((prev) => {
      if (!prev) return prev;
      const changed = (["status", "step", "pct", "step_done"] as const).some((k) => k in update && update[k] !== prev[k]);
      return { ...prev, ...update, ...(changed ? { updated_at: new Date().toISOString() } : {}) };
    });
    if (update.status === "done") void check().catch(() => setLoadFailed(true));
  };

  // The case's live stream (shared with every other screen) moves the job on; a finished one is not followed.
  const live = useJob(job && !finished(job.status) ? caseId : null, job?.id ?? null);
  useEffect(() => {
    if (live) onUpdate(live);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [live]);

  const load = useCallback(() => {
    setLoadFailed(false);
    check().catch(() => setLoadFailed(true));
  }, [check]);

  useEffect(() => {
    load();
  }, [load]);

  async function start() {
    setBusy(true);
    setActionError(null);
    try {
      const { job_id } = await unwrap(api.POST("/v1/cases/{case_id}/process", casePath(caseId)));
      setStopped(false);
      setJob({ id: job_id, kind: "process_bundle", status: "queued", step: null, pct: 0, eta_seconds: null, error_code: null });
    } catch (error) {
      setActionError(errorMessage(error, OWN));
    } finally {
      setBusy(false);
    }
  }

  async function retry() {
    setBusy(true);
    setActionError(null);
    try {
      const { requeued } = await unwrap(api.POST("/v1/cases/{case_id}/process/retry", casePath(caseId)));
      setStopped(false);
      setNothingRestarted(requeued === 0 && job?.status !== "failed");
      await check();
    } catch (error) {
      setActionError(errorMessage(error, OWN));
    } finally {
      setBusy(false);
    }
  }

  async function stop() {
    setBusy(true);
    setActionError(null);
    try {
      await unwrap(api.POST("/v1/cases/{case_id}/process/cancel", casePath(caseId)));
      setStopped(true);
      setJob(null);
    } catch (error) {
      setActionError(errorMessage(error, OWN));
    } finally {
      setBusy(false);
    }
  }

  if (loadFailed) return <div className="av-page"><LoadError onRetry={load} /></div>;
  if (job === undefined) return <div className="av-page"><Loading /></div>;

  if (job && job.eta_seconds !== estimate.current.seconds) estimate.current = { seconds: job.eta_seconds, at: Date.now() };

  const files = info.data?.documents.filter((d) => d.kind === "records").length ?? 0;
  const others = (info.data?.documents.length ?? 0) - files;
  const kept = info.data?.exhibits ?? [];
  const exhibits = kept.length;
  const audioOnly = exhibits > 0 && kept.every((e) => e.media_type.startsWith("audio/"));
  // Until the pages are numbered, the count is the one the reading step is working through.
  const counted = job && (job.step === "split" || job.step === "ocr") ? (job.step_total ?? 0) : 0;
  const pages = info.data?.pages || counted;
  const num = (n: number) => new Intl.NumberFormat(pack.locale).format(n);
  // Over the case's processing limit the job waits for Avodeck support (`support_job_action`): nothing here moves it.
  const atLimit = job?.status === "paused" && job.error_code === "cost_guard";
  const running = job && !finished(job.status) && !atLimit;
  const size = !files ? "" : pages > 0 ? wn("preparing.size", files, pack.locale, { pages: num(pages) }) : wn("preparing.files", files, pack.locale);
  const apart = size && others > 0 ? wn("preparing.others", others, pack.locale) : "";
  const working = job?.status === "running";
  const left = working && job.eta_seconds != null ? timeLeft(job.eta_seconds, Math.max(0, now - estimate.current.at) / 1000, pack.locale) : "";
  const current = job ? (job.status === "done" ? STEPS.length : STEPS.indexOf(job.step as (typeof STEPS)[number])) : -1;
  const queued = job?.status === "queued";
  const changedAt = job?.updated_at ? Date.parse(job.updated_at) : NaN;
  const idleSeconds = running && !Number.isNaN(changedAt) ? Math.max(0, Math.floor((now - changedAt) / 1000)) : null;
  const idleMinutes = idleSeconds == null ? null : Math.floor(idleSeconds / 60);
  const stuck = idleMinutes != null && idleMinutes >= STUCK_MINUTES;
  const questions = screenPath("questions", { caseId });

  const stopButton =
    running && uploads ? (
      <Button variant="quiet" onClick={stop} disabled={busy}>{w("preparing.stop")}</Button>
    ) : null;

  return (
    <div className="av-page pl-preparing">
      <header className="pl-preparing__head">
        <PagesPicture label={w("preparing.picture")} />
        <h1>{w("preparing.title")}</h1>
        {(size || left) && <p className="pl-lead">{[size, apart, left].filter(Boolean).join(" ")}</p>}
        {working && job.eta_seconds == null && <p className="pl-note">{w("preparing.left_unknown")}</p>}
      </header>
      {actionError && <Notice tone="error"><p>{actionError}</p></Notice>}
      {nothingRestarted && <Notice><p>{w("preparing.nothing_to_restart")}</p></Notice>}
      {stopped && <Notice><p>{w("preparing.stopped")}</p></Notice>}
      {job === null && !stopped && <Notice><p>{w("preparing.nothing")}</p></Notice>}
      {job?.status === "paused" && (
        <Notice tone={atLimit ? "warning" : "info"}>
          {atLimit ? (
            <>
              <p>{w("preparing.limit")}</p>
              <p>{w("preparing.limit_support")}</p>
            </>
          ) : (
            <p>{w("preparing.paused")}</p>
          )}
          <p>{w("preparing.paused_ref")}</p>
          <p className="av-mono pl-ref">{w("preparing.paused_case", { ref: shortRef(caseId) })}</p>
          <p className="av-mono pl-ref">{w("preparing.paused_job", { ref: shortRef(job.id) })}</p>
        </Notice>
      )}
      {job?.status === "failed" && (
        <Notice tone="error">
          <p>{w("preparing.failed")}</p>
          {uploads && <Button variant="secondary" onClick={retry} disabled={busy}>{w("preparing.again")}</Button>}
        </Notice>
      )}
      {job === null && uploads && (
        <div className="pl-actions">
          <Button onClick={start} disabled={busy}>{w("preparing.start")}</Button>
        </div>
      )}
      {queued && (
        <Notice>
          <div className="pl-waiting"><Spinner /><p>{w("preparing.waiting")}</p></div>
        </Notice>
      )}
      {running && idleMinutes != null && (
        <p className="pl-lead">
          {stuck
            ? wn("preparing.stuck", idleMinutes, pack.locale)
            : idleMinutes >= 1
              ? wn("preparing.changed", idleMinutes, pack.locale)
              : idleSeconds! < 10
                ? w("preparing.changed_now")
                : w("preparing.changed_seconds", { n: Math.floor(idleSeconds! / 10) * 10 })}
        </p>
      )}
      {stuck && uploads && (
        <div className="pl-actions">
          <Button variant="secondary" onClick={retry} disabled={busy}>{w("preparing.again")}</Button>
        </div>
      )}
      {job && !queued && !atLimit && !NO_STEPS.has(job.kind) && (
        <ol className="av-card pl-steps" aria-label={w("preparing.steps")}>
          {STEPS.map((step, i) => {
            const state = i < current ? "done" : i === current ? "current" : "waiting";
            return (
              <li key={step} className={`pl-step pl-step--${state}`}>
                {state === "current" ? <Spinner /> : <StepMark state={state} />}
                <div className="pl-step__body">
                  <div className="pl-step__line">
                    <span className="pl-step__name">{w(`preparing.step.${step}`)}</span>
                    {state === "current" && job.step_total != null && job.step_total > 0 && (
                      <span className="av-mono pl-step__count">{w("preparing.count", { done: num(job.step_done ?? 0), total: num(job.step_total) })}</span>
                    )}
                    {state === "done" && pages > 0 && COUNTED.has(step) && <span className="av-mono pl-step__count">{num(pages)}</span>}
                  </div>
                  <span className="av-visually-hidden">{w(`preparing.state.${state}`)}</span>
                  {state === "current" && <StepBar job={job} label={w("preparing.count", { done: num(job.step_done ?? 0), total: num(job.step_total ?? 0) })} />}
                </div>
              </li>
            );
          })}
        </ol>
      )}
      <div className="pl-notes">
        <p>
          <span className="pl-kept">
            <LockIcon />
            {w("preparing.kept")}
          </span>
        </p>
        <p>{w("preparing.close")}</p>
        {exhibits > 0 && <p>{wn(audioOnly ? "preparing.exhibits_audio" : "preparing.exhibits", exhibits, pack.locale)}</p>}
        {stopButton}
        {questions && (
          <p>
            <TextLink to={questions}>{w("preparing.meanwhile")}</TextLink>
          </p>
        )}
      </div>
    </div>
  );
}

/** The estimate counted down by its age, in words that never sit on one number once it has run out. */
function timeLeft(estimate: number, age: number, locale: string) {
  const left = estimate - age;
  if (left > 60) return wn("preparing.left", Math.ceil(left / 60), locale);
  if (left > 20) return w("preparing.left_minute");
  return left > -60 ? w("preparing.left_nearly") : w("preparing.left_longer");
}

/** The bar draws the same figure as the count beside it; a step with no count shows the job's percentage. */
function StepBar({ job, label }: { job: Job; label: string }) {
  if (job.step_total != null && job.step_total > 0) return <ProgressBar value={job.step_done ?? 0} max={job.step_total} label={label} />;
  if (job.pct == null) return null;
  const pct = Math.max(0, Math.min(100, job.pct));
  return <ProgressBar value={pct} max={100} label={w("preparing.progress", { pct })} />;
}

function StepMark({ state }: { state: "done" | "current" | "waiting" }) {
  return (
    <svg className={`pl-step__mark pl-step__mark--${state}`} width="34" height="34" viewBox="0 0 34 34" aria-hidden="true" focusable="false">
      <circle cx="17" cy="17" r="15" />
      {state === "done" && <path d="M11 17.5l4 4 8-8" />}
    </svg>
  );
}
