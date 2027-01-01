// Page states and the expert's own record of them (ADR 0050, flag PIPELINE_PROGRESSIVE_READY). The server decides
// everything: what is open, who may settle it and whether it still stands. Nothing is chosen for the expert. With the
// flag off `useReadingState` answers null and none of this is drawn. Refreshed from the case stream, never polled.
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { errorMessage } from "../../foundation/lib/errors";
import { fieldWord } from "../../foundation/lib/packWords";
import { useCaseJobs, useOnCaseChange } from "../../foundation/lib/sse";
import { useResource } from "../../foundation/lib/useResource";
import { t } from "../../foundation/i18n";
import { api, ApiError, unwrap, type Schemas } from "../../foundation/platform-client";
import { Button, ChoiceCards, Notice } from "../../foundation/ui";
import { casePath, count } from "./data";
import { w, type WordKey } from "./words";

export type ReadingState = Schemas["ReadingState"];
type Item = Schemas["OpenItem"];
type Disposition = Schemas["DispositionIn"]["disposition"];
type Outcome = Schemas["OwnEyesIn"]["outcome"];
type Word = { word_id: string; text: string };

const BETWEEN_MS = 2000; // the pause the case stream's own reloads keep
const SHOWN_AT_ONCE = 500; // as the other piles

/** `useOnCaseChange` that also follows a job's counts: one job can move many pages without changing status. */
function useOnProgress(caseId: string | null, reload: () => void) {
  const jobs = useCaseJobs(caseId);
  const latest = useRef(reload);
  latest.current = reload;
  const last = useRef(0);
  const pending = useRef<number | undefined>(undefined);
  const signature = jobs ? jobs.map((j) => `${j.id}:${j.status}:${j.step}:${j.pct}:${j.step_done}`).sort().join("|") : null;
  useEffect(() => {
    if (signature === null || pending.current !== undefined) return;
    const run = () => {
      pending.current = undefined;
      last.current = Date.now();
      latest.current();
    };
    const wait = last.current + BETWEEN_MS - Date.now();
    if (wait <= 0) run();
    else pending.current = window.setTimeout(run, wait); // clock, not data: it only spaces out reloads
  }, [signature]);
  useEffect(
    () => () => {
      window.clearTimeout(pending.current);
      pending.current = undefined;
    },
    [],
  );
}

export function useReadingState(caseId: string) {
  const state = useResource(() => unwrap(api.GET("/v1/cases/{case_id}/reading-state", casePath(caseId))), [caseId]);
  useOnProgress(state.data?.enabled && !state.data.complete ? caseId : null, state.reload);
  return { data: state.data?.enabled ? state.data : null, reload: state.reload };
}

const STATE_WORDS: Partial<Record<Schemas["ReadingStatePage"]["state"], WordKey>> = {
  cut: "state.cut",
  words_available: "state.words_available",
  failed: "state.failed",
};

/** The words for a page's state; nothing extra once its facts are there. */
export const stateWords = (page: Schemas["ReadingStatePage"] | undefined): string | null => {
  const key = page && STATE_WORDS[page.state];
  return key ? w(key) : null;
};

export function PageStatus({ page }: { page: Schemas["ReadingStatePage"] | undefined }) {
  const words = stateWords(page);
  if (!words && !page?.checked_by_you) return null;
  return (
    <>
      {words && <Notice>{words}</Notice>}
      {page?.checked_by_you && <p className="rd-note">{w("state.checked_by_you")}</p>}
    </>
  );
}

export function Counts({ state, locale }: { state: ReadingState; locale: string | null | undefined }) {
  return (
    <p className="rd-counts">
      <span>{w("state.processed", { done: count(state.processed, locale), total: count(state.total, locale) })}</span>{" "}
      <span>{w("state.facts_found", { count: state.pages_with_facts, pages: count(state.pages_with_facts, locale) })}</span>
    </p>
  );
}

/** Where a refusal is shown: beside the card, region or button that was pressed. */
type Problem = { at: string; code: string | null; text: string };

const OWN_WORDS: Partial<Record<string, WordKey>> = {
  changed: "review.changed",
  other_note_first: "review.other_note_first",
  cannot_swap: "review.cannot_swap",
};

function Refused({ caseId, problem, at }: { caseId: string; problem: Problem | null; at: string }) {
  if (problem?.at !== at) return null;
  return (
    <Notice tone="error">
      {problem.text}
      {problem.code === "served_use_supplementary" && (
        <>
          {" "}
          <Link className="av-text-link" to={`/cases/${caseId}/correct-report`}>
            {t("errors.served_use_supplementary_action")}
          </Link>
        </>
      )}
    </Notice>
  );
}

/** What is open on a page the expert has read, and the actions on it. `live` while the bundle is still being
 * processed. `onChanged` reloads the page's suggestions. The page's words are the reader's own. */
export function usePageReview(caseId: string, pageNo: number, on: boolean, live: boolean, onChanged: () => void) {
  const path = { case_id: caseId, page_no: pageNo };
  const resource = useResource(
    () => (on ? unwrap(api.GET("/v1/cases/{case_id}/pages/{page_no}/review", { params: { path } })) : Promise.resolve(null)),
    [caseId, pageNo, on],
  );
  const review = on ? (resource.data ?? null) : null;
  useOnProgress(on && live ? caseId : null, resource.reload);
  useOnCaseChange(on && !live ? caseId : null, resource.reload);
  const needsWords = !!review && (review.regions.length > 0 || review.items.some((i) => (i.conflicts ?? []).length > 0));
  // The system changed what the page holds while it was open: its suggestions have too.
  const seenResult = useRef<string | null>(null);
  useEffect(() => {
    const now = review?.result_hash ?? null;
    if (seenResult.current && now && seenResult.current !== now) onChanged();
    if (now) seenResult.current = now;
  }, [review?.result_hash]); // eslint-disable-line react-hooks/exhaustive-deps
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<Problem | null>(null);

  /** Sends one action with the result the expert is looking at; whatever happened, the page is loaded again. */
  async function send(at: string, run: (seen: { result_hash: string }) => Promise<unknown>): Promise<boolean> {
    if (!review || busy) return false;
    setBusy(true);
    setProblem(null);
    try {
      await run({ result_hash: review.result_hash });
      return true;
    } catch (error) {
      const code = error instanceof ApiError ? error.code : null;
      const own = code ? OWN_WORDS[code] : undefined;
      setProblem({ at, code, text: own ? w(own) : errorMessage(error) });
      return false;
    } finally {
      setBusy(false);
      resource.reload();
      onChanged();
    }
  }

  return {
    caseId,
    review,
    needsWords,
    busy,
    problem,
    acknowledge: () => send("new", (seen) => unwrap(api.POST("/v1/cases/{case_id}/pages/{page_no}/late-facts/acknowledge", { params: { path }, body: seen }))),
    resolve: (factId: string, body: Omit<Schemas["ResolveIn"], "result_hash">) =>
      send(factId, (seen) => unwrap(api.POST("/v1/cases/{case_id}/facts/{fact_id}/resolve", { params: { path: { case_id: caseId, fact_id: factId } }, body: { ...seen, ...body } }))),
    settleRegion: (regionId: string, disposition: Disposition) =>
      send(regionId, (seen) => unwrap(api.POST("/v1/cases/{case_id}/pages/{page_no}/regions/{region_id}/disposition", { params: { path: { ...path, region_id: regionId } }, body: { ...seen, disposition } }))),
    ownEyes: (body: { outcome: Outcome; limitation?: string }) =>
      send("look", (seen) => unwrap(api.POST("/v1/cases/{case_id}/pages/{page_no}/own-eyes", { params: { path }, body: { ...seen, ...body } as Schemas["OwnEyesIn"] }))),
  };
}

export type PageReviewState = ReturnType<typeof usePageReview>;

const said = (words: Word[], ids: string[]) => words.filter((x) => ids.includes(x.word_id)).map((x) => x.text).join(" ");

/** The page's words as the reader holds them; `failed` when they could not be loaded. */
export type PageWordsHeld = { words: Word[] | null; failed: boolean };

/** Why a fact cannot be checked yet, and the choices, on its card. */
export function FactChoices({ factId, kind, pack, state, held, canSettle }: { factId: string; kind: string; pack: Schemas["CasePack"]; state: PageReviewState; held: PageWordsHeld; canSettle: boolean }) {
  const item: Item | undefined = state.review?.items.find((i) => i.fact_id === factId);
  if (!item) {
    return state.review?.late_facts.includes(factId) ? (
      <div className="rd-open">
        <p className="rd-open__why">{w("review.late")}</p>
      </div>
    ) : null;
  }
  const { busy, resolve } = state;
  const words = held.words ?? [];
  const choose = (label: string, body: Parameters<typeof resolve>[1], key?: string, waiting = false) =>
    canSettle && (
      <Button key={key ?? label} variant="secondary" disabled={busy || waiting} onClick={() => void resolve(factId, body)}>
        {label}
      </Button>
    );
  return (
    <div className="rd-open">
      <p className="rd-open__why">{w("review.cannot_check")}</p>
      <Refused caseId={state.caseId} problem={state.problem} at={factId} />
      {item.needs.includes("incomplete") && (
        <>
          <p>{w("review.incomplete")}</p>
          {choose(w("review.complete_as_is"), { item: "incomplete", choice: "complete_as_is" })}
        </>
      )}
      {(item.conflicts ?? []).length > 0 && held.failed && !held.words && <Notice tone="error">{w("review.words_failed")}</Notice>}
      {(item.conflicts ?? []).map((c) => (
        <div key={c.field} className="rd-open__choices">
          <p>{w("review.conflict", { field: fieldWord(pack, kind, c.field) })}</p>
          {choose(w("review.keep", { words: said(words, c.first_word_ids) }), { item: "conflict", field: c.field, choice: "keep_first" }, "first", !held.words)}
          {c.other_word_ids.map((ids) =>
            choose(w("review.keep", { words: said(words, ids) }), { item: "conflict", field: c.field, choice: "keep_other", word_ids: ids }, ids.join(), !held.words),
          )}
        </div>
      ))}
      {item.needs.includes("possible_duplicate") && !(item.duplicates ?? []).length && (
        <>
          <p>{w("review.duplicate_unnamed")}</p>
          {choose(w("review.complete_as_is"), { item: "possible_duplicate", choice: "both_stand" })}
        </>
      )}
      {item.needs.includes("possible_duplicate") &&
        (item.duplicates ?? []).map((d, i) => {
          if (d.fact_id === null) return <p key={i}>{w("review.duplicate_unread")}</p>;
          const pair = { item: "possible_duplicate" as const, other_fact_id: d.fact_id, other_result_version: d.result_version };
          return (
            <div key={d.fact_id} className="rd-open__choices">
              <p>{w("review.duplicate", { page: d.page_no ?? "" })}</p>
              {choose(w("review.same_record"), { ...pair, choice: "same_record" })}
              {choose(w("review.both_stand"), { ...pair, choice: "both_stand" })}
            </div>
          );
        })}
    </div>
  );
}

const DISPOSITIONS: Disposition[] = ["fact_extracted", "no_fact", "illegible", "duplicate_or_struck", "unresolved_disclosed"];
const OUTCOMES: Outcome[] = ["legible", "partly_legible", "illegible", "no_relevant_information"];

/** New information, parts of the page to check, and the expert's own look at the picture. */
export function PagePanel({ state, held, canSettle }: { state: PageReviewState; held: PageWordsHeld; canSettle: boolean }) {
  const [looking, setLooking] = useState(false);
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const [limitation, setLimitation] = useState("");
  const { caseId, review, busy, problem } = state;
  const words = held.words ?? [];
  if (!review) return null;
  // Said here when what was pressed has gone from the page since (its card or part is no longer there to say it).
  const gone = problem && !["new", "look", ...review.items.map((i) => i.fact_id), ...review.late_facts, ...review.regions.map((r) => r.id)].includes(problem.at);
  async function save() {
    if (!outcome) return;
    if (await state.ownEyes({ outcome, ...(limitation.trim() ? { limitation: limitation.trim() } : {}) })) {
      setLooking(false);
      setOutcome(null);
      setLimitation("");
    }
  }
  return (
    <>
      <Refused caseId={caseId} problem={problem} at="new" />
      {gone && <Refused caseId={caseId} problem={problem} at={problem.at} />}
      {review.new_information && (
        <div className="rd-open">
          <p className="rd-open__why">{w("state.new_information")}</p>
          {canSettle && (
            <Button variant="secondary" disabled={busy} onClick={() => void state.acknowledge()}>
              {w("review.acknowledge")}
            </Button>
          )}
        </div>
      )}
      {review.regions.length > 0 && (
        <section className="rd-open" aria-labelledby="rd-regions">
          <h2 id="rd-regions">{w("state.regions")}</h2>
          {held.failed && !held.words && <Notice tone="error">{w("review.words_failed")}</Notice>}
          {review.regions.map((r) => (
            <div key={r.id} className="rd-open__choices">
              <p>{`“${said(words, r.word_ids)}”`}</p>
              {r.checked_by_you && <p className="rd-note">{w("state.checked_by_you")}</p>}
              <Refused caseId={caseId} problem={problem} at={r.id} />
              {canSettle &&
                DISPOSITIONS.map((d) => (
                  <Button key={d} variant="secondary" aria-pressed={r.disposition === d} disabled={busy} onClick={() => void state.settleRegion(r.id, d)}>
                    {w(`review.region.${d}`)}
                  </Button>
                ))}
            </div>
          ))}
        </section>
      )}
      <Refused caseId={caseId} problem={problem} at="look" />
      {!looking ? (
        <Button variant="quiet" onClick={() => setLooking(true)}>
          {w("review.look")}
        </Button>
      ) : (
        <div className="rd-open">
          <ChoiceCards label={w("review.outcome")} value={outcome} onChange={(v) => setOutcome(v as Outcome)} options={OUTCOMES.map((o) => ({ value: o, label: w(`review.outcome.${o}`) }))} />
          <label className="rd-open__choices">
            <span className="rd-label">{w("review.limitation")}</span>
            <textarea className="av-textarea" rows={3} maxLength={2000} value={limitation} onChange={(e) => setLimitation(e.target.value)} />
          </label>
          <Button disabled={busy || !outcome} onClick={() => void save()}>
            {w("review.save")}
          </Button>
          <Button variant="quiet" onClick={() => setLooking(false)}>
            {w("review.cancel")}
          </Button>
        </div>
      )}
    </>
  );
}

/** The pages the server says are not sorted yet, a part at a time, so that a large bundle stays usable. */
export function Unsorted({ caseId, pages }: { caseId: string; pages: number[] }) {
  const [shown, setShown] = useState(SHOWN_AT_ONCE);
  if (pages.length === 0) return null;
  return (
    <section className="rd-unsorted" aria-labelledby="rd-unsorted">
      <h2 id="rd-unsorted">{w("state.unsorted")}</h2>
      <ul>
        {pages.slice(0, shown).map((page) => (
          <li key={page}>
            <Link className="av-text-link" to={`/cases/${caseId}/read/${page}`}>
              {w("read.page_alt", { page })}
            </Link>
          </li>
        ))}
      </ul>
      {pages.length > shown && (
        <Button variant="outline" onClick={() => setShown(shown + SHOWN_AT_ONCE)}>
          {w("piles.more")}
        </Button>
      )}
    </section>
  );
}
