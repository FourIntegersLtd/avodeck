// Page states and the expert's own record of them (ADR 0050, flag PIPELINE_PROGRESSIVE_READY). The server decides
// everything: what is open, who may settle it and whether it still stands. Nothing is chosen for the expert. With the
// flag off `useReadingState` answers null and none of this is drawn. Refreshed on the case's changes, never polled.
import { useEffect, useState } from "react";
import { errorMessage } from "../../foundation/lib/errors";
import { useOnCaseChange } from "../../foundation/lib/sse";
import { useResource } from "../../foundation/lib/useResource";
import { api, ApiError, unwrap, type Schemas } from "../../foundation/platform-client";
import { Button, ChoiceCards, Notice } from "../../foundation/ui";
import { casePath, count } from "./data";
import { w, type WordKey } from "./words";

export type ReadingState = Schemas["ReadingState"];
type Item = Schemas["OpenItem"];
type Disposition = Schemas["DispositionIn"]["disposition"];
type Outcome = Schemas["OwnEyesIn"]["outcome"];
type Word = { word_id: string; text: string };

export function useReadingState(caseId: string) {
  const state = useResource(() => unwrap(api.GET("/v1/cases/{case_id}/reading-state", casePath(caseId))), [caseId]);
  useOnCaseChange(state.data?.enabled && !state.data.complete ? caseId : null, state.reload);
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

/** What is open on a page the expert has read, and the actions on it. `onChanged` reloads the page's suggestions. */
export function usePageReview(caseId: string, pageNo: number, on: boolean, onChanged: () => void) {
  const path = { case_id: caseId, page_no: pageNo };
  const resource = useResource(
    () => (on ? unwrap(api.GET("/v1/cases/{case_id}/pages/{page_no}/review", { params: { path } })) : Promise.resolve(null)),
    [caseId, pageNo, on],
  );
  const review = on ? (resource.data ?? null) : null;
  useOnCaseChange(on ? caseId : null, resource.reload);
  const needsWords = !!review && (review.regions.length > 0 || review.items.some((i) => (i.conflicts ?? []).length > 0));
  const words = useResource(
    () => (needsWords ? unwrap(api.GET("/v1/cases/{case_id}/pages/{page_no}/words", { params: { path: { case_id: caseId, page_no: String(pageNo) } } })).then((r) => r.words) : Promise.resolve([])),
    [caseId, pageNo, needsWords],
  );
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  useEffect(() => setProblem(null), [pageNo]);

  /** Sends one action with the result the expert is looking at; whatever happened, the page is loaded again. */
  async function send(run: (seen: { result_hash: string }) => Promise<unknown>): Promise<boolean> {
    if (!review || busy) return false;
    setBusy(true);
    setProblem(null);
    try {
      await run({ result_hash: review.result_hash });
      return true;
    } catch (error) {
      setProblem(error instanceof ApiError && error.status === 409 ? w("review.changed") : errorMessage(error));
      return false;
    } finally {
      setBusy(false);
      resource.reload();
      onChanged();
    }
  }

  return {
    review,
    words: words.data ?? [],
    busy,
    problem,
    acknowledge: () => send((seen) => unwrap(api.POST("/v1/cases/{case_id}/pages/{page_no}/late-facts/acknowledge", { params: { path }, body: seen }))),
    resolve: (factId: string, body: Omit<Schemas["ResolveIn"], "result_hash">) =>
      send((seen) => unwrap(api.POST("/v1/cases/{case_id}/facts/{fact_id}/resolve", { params: { path: { case_id: caseId, fact_id: factId } }, body: { ...seen, ...body } }))),
    settleRegion: (regionId: string, disposition: Disposition) =>
      send((seen) => unwrap(api.POST("/v1/cases/{case_id}/pages/{page_no}/regions/{region_id}/disposition", { params: { path: { ...path, region_id: regionId } }, body: { ...seen, disposition } }))),
    ownEyes: (body: { outcome: Outcome; limitation?: string }) =>
      send((seen) => unwrap(api.POST("/v1/cases/{case_id}/pages/{page_no}/own-eyes", { params: { path }, body: { ...seen, ...body } as Schemas["OwnEyesIn"] }))),
  };
}

export type PageReviewState = ReturnType<typeof usePageReview>;

const said = (words: Word[], ids: string[]) => words.filter((x) => ids.includes(x.word_id)).map((x) => x.text).join(" ");

/** Why a fact cannot be checked yet, and the choices, on its card. */
export function FactChoices({ factId, state, canSettle }: { factId: string; state: PageReviewState; canSettle: boolean }) {
  const item: Item | undefined = state.review?.items.find((i) => i.fact_id === factId);
  if (!item) return null;
  const { busy, words, resolve } = state;
  const choose = (label: string, body: Parameters<typeof resolve>[1], key?: string) =>
    canSettle && (
      <Button key={key ?? label} variant="secondary" disabled={busy} onClick={() => void resolve(factId, body)}>
        {label}
      </Button>
    );
  return (
    <div className="rd-open">
      <p className="rd-open__why">{w("review.cannot_check")}</p>
      {item.needs.includes("incomplete") && (
        <>
          <p>{w("review.incomplete")}</p>
          {choose(w("review.complete_as_is"), { item: "incomplete", choice: "complete_as_is" })}
        </>
      )}
      {(item.conflicts ?? []).map((c) => (
        <div key={c.field} className="rd-open__choices">
          <p>{w("review.conflict")}</p>
          {choose(w("review.keep", { words: said(words, c.first_word_ids) }), { item: "conflict", field: c.field, choice: "keep_first" }, "first")}
          {c.other_word_ids.map((ids) =>
            choose(w("review.keep", { words: said(words, ids) }), { item: "conflict", field: c.field, choice: "keep_other", word_ids: ids }, ids.join()),
          )}
        </div>
      ))}
      {item.needs.includes("possible_duplicate") &&
        (item.duplicates ?? []).map((d, i) =>
          d.fact_id === null ? (
            <p key={i}>{w("review.duplicate_unread")}</p>
          ) : (
            <div key={d.fact_id} className="rd-open__choices">
              <p>{w("review.duplicate", { page: d.page_no ?? "" })}</p>
              {choose(w("review.same_record"), { item: "possible_duplicate", choice: "same_record", other_fact_id: d.fact_id })}
              {choose(w("review.both_stand"), { item: "possible_duplicate", choice: "both_stand", other_fact_id: d.fact_id })}
            </div>
          ),
        )}
    </div>
  );
}

const DISPOSITIONS: Disposition[] = ["fact_extracted", "no_fact", "illegible", "duplicate_or_struck", "unresolved_disclosed"];
const OUTCOMES: Outcome[] = ["legible", "partly_legible", "illegible", "no_relevant_information"];

/** New information, parts of the page to check, and the expert's own look at the picture. */
export function PagePanel({ state, canSettle }: { state: PageReviewState; canSettle: boolean }) {
  const [looking, setLooking] = useState(false);
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const [limitation, setLimitation] = useState("");
  const { review, words, busy, problem } = state;
  if (!review) return null;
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
      {problem && <Notice tone="error">{problem}</Notice>}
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
          {review.regions.map((r) => (
            <div key={r.id} className="rd-open__choices">
              <p>{`“${said(words, r.word_ids)}”`}</p>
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
      {!looking ? (
        <Button variant="quiet" onClick={() => setLooking(true)}>
          {w("review.look")}
        </Button>
      ) : (
        <div className="rd-open">
          <ChoiceCards label={w("review.outcome")} value={outcome} onChange={(v) => setOutcome(v as Outcome)} options={OUTCOMES.map((o) => ({ value: o, label: w(`review.outcome.${o}`) }))} />
          <label className="rd-open__choices">
            <span className="rd-label">{w("review.limitation")}</span>
            <textarea className="av-input" rows={3} maxLength={2000} value={limitation} onChange={(e) => setLimitation(e.target.value)} />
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
