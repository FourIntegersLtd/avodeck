// S06b Issues in this case (decision 0039, flag `focus_filter`): each issue the letter raises, in its own words,
// with the related words we will look for. The expert ticks the words that help, adds their own issues and
// words, and confirms once. The server finds the issues and the words; the browser only shows them and sends
// what the expert did (rule 1: nothing is hidden, the issues only decide what comes first). The expert also sets the
// dates they will read in full (decision 0048); the server refuses a confirm without them.
import { useEffect, useRef, useState } from "react";
import { useParams } from "react-router-dom";
import { t } from "../../foundation/i18n";
import { formatList, formatNumber } from "../../foundation/i18n/dates";
import { useConfirm } from "../../foundation/lib/confirm";
import { errorMessage } from "../../foundation/lib/errors";
import { useFocusChoice } from "../../foundation/lib/focus";
import { useOnCaseChange } from "../../foundation/lib/sse";
import { useResource } from "../../foundation/lib/useResource";
import { api, ApiError, ifMatch, unwrap, type Schemas } from "../../foundation/platform-client";
import { Button, Checkbox, LinkButton, LoadError, Loading, Notice, TextField, useBusy } from "../../foundation/ui";
import { EventDate, ReadingDates, useEventDate, useReadingDates } from "./ReadingDates";
import { TextArea, versionTag } from "./shared";
import { useTicks } from "./useTicks";
import { sw } from "./words";

type Issue = Schemas["FocusIssueOut"];
type Term = Schemas["IssueTermOut"];
type Focus = Schemas["FocusOut"];
type Confirmed = Schemas["FocusConfirmedOut"];

/** Everything the expert attests to when they confirm, as one text: the issues with their wording and ticked words, and the dates. */
const attested = (issues: Issue[], start: string, end: string, event: string) =>
  JSON.stringify([issues.map((i) => [i.id, i.confirmed_text ?? i.text_verbatim, i.status === "removed", i.terms.map((w) => `${w.ticked} ${w.term}`).sort()]), start, end, event]);

/** An issue's words as the expert sees them: a word two topics share has a row for each, and is one word with one tick. */
function wordsOf(terms: Term[]): { rows: Term[]; ticked: boolean }[] {
  const byWord = new Map<string, Term[]>();
  for (const term of terms) byWord.set(term.term.toLowerCase(), [...(byWord.get(term.term.toLowerCase()) ?? []), term]);
  return [...byWord.values()].map((rows) => ({ rows, ticked: rows.some((r) => r.ticked) }));
}

export function Issues() {
  const { caseId = "" } = useParams();
  const choice = useFocusChoice(caseId);
  if (choice.error) return <div className="av-page"><LoadError onRetry={choice.reload} /></div>;
  if (!choice.data) return <div className="av-page"><Loading /></div>;
  // The choice is the expert's (decision 0039, amended): with it off there are no issues to show, and nothing is lost.
  if (!choice.data.on) {
    return (
      <div className="av-page av-stack">
        <Notice>
          <p>{sw("issues.off")}</p>
        </Notice>
        <div>
          <LinkButton variant="secondary" to={`/cases/${caseId}/questions`}>{sw("issues.off_back")}</LinkButton>
        </div>
      </div>
    );
  }
  return <IssuesLoaded caseId={caseId} />;
}

function IssuesLoaded({ caseId }: { caseId: string }) {
  const path = { params: { path: { case_id: caseId } } };
  const found = useResource(() => unwrap(api.GET("/v1/cases/{case_id}/focus", path)), [caseId]);
  const { reload } = found;
  useOnCaseChange(found.data?.reading ? caseId : null, reload);
  if (found.error) return <div className="av-page"><LoadError onRetry={reload} /></div>;
  if (!found.data) return <div className="av-page"><Loading /></div>;
  return <IssuesView caseId={caseId} focus={found.data} reload={reload} />;
}

function IssuesView({ caseId, focus, reload }: { caseId: string; focus: Focus; reload: () => void }) {
  const [notice, setNotice] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const page = useRef<HTMLDivElement>(null);
  const [stops, setStops] = useState(0); // how often Confirm stopped at something typed and not saved
  const confirming = useBusy();
  const finding = useBusy();
  const ask = useConfirm();
  const [saved, setSaved] = useState(false);
  const [mustRead, setMustRead] = useState<string | null>(null); // how the last confirm changed the number
  const dates = useReadingDates(caseId, focus.period);
  const event = useEventDate(caseId, focus.index_date ?? "");
  const typing = dates.unsaved || event.unsaved;
  const ticks = useTicks(caseId, reload);
  const issues = focus.issues.map((i) => ({ ...i, terms: i.terms.map(ticks.shown) }));
  const live = issues.filter((i) => i.status !== "removed");
  const ticked = live.reduce((n, i) => n + wordsOf(i.terms).filter((w) => w.ticked).length, 0);
  // The server compares what a confirm would record with the last confirmed version: only a confirm puts a change in force.
  // Without the dates to read in full a version confirmed earlier must be confirmed again (decision 0048).
  const waiting = focus.pending_changes || focus.packs_updated || typing; // the expert's changes, or our lists' (R10-16)
  const done = focus.version !== null && focus.period !== null && !waiting && live.every((i) => i.status !== "suggested");
  const unconfirmed = focus.version !== null && waiting;

  const waitingIssues = live.filter((i) => i.status === "suggested").length;
  const allOut = live.length === 0; // every issue taken out: a case confirmed before confirms that too
  const unticked = focus.unticked_for_you;
  const waitingWords = focus.packs_updated && !focus.pending_changes && !typing ? "issues.packs_updated" : allOut ? "issues.pending_none" : "issues.pending";

  const stale = (message = sw("issues.changed")) => {
    setNotice(message);
    reload();
  };
  const find = () =>
    finding.run(async () => {
      setNotice(null);
      try {
        await unwrap(api.POST("/v1/cases/{case_id}/focus/find-issues", { params: { path: { case_id: caseId } } }));
        reload();
      } catch (err) {
        setNotice(errorMessage(err));
      }
    });
  const askWithoutWords = (numbers: number[]) => {
    const bare = numbers.map((number) => sw("issues.number", { number }));
    return ask({ title: sw("issues.bare_title"), message: sw("issues.bare", { issues: formatList(bare, null) }), confirmLabel: sw("issues.bare_yes"), cancelLabel: sw("issues.bare_no") });
  };
  // One button saves everything: the dates as typed, then the issues and ticked words. A date refused stops it there.
  // It confirms only what was on the screen when it was pressed: anything else is shown first (audit row FR-02).
  const confirm = () =>
    confirming.run(async () => {
      setNotice(null);
      setSaved(false);
      setMustRead(null);
      const draft = page.current?.querySelector<HTMLElement>("form[data-unsaved] :is(input, textarea)");
      if (draft) {
        setStops((n) => n + 1);
        return draft.focus();
      }
      if (!(await ticks.settled())) return; // the issue says why
      const path = { params: { path: { case_id: caseId } } };
      // The server refuses an issue with no ticked word until the expert says to go on. When dates were typed too, that
      // is asked first, so that going back leaves nothing half saved.
      let goingOn = false;
      if (dates.unsaved || event.unsaved) {
        try {
          const before: Focus = await unwrap(api.GET("/v1/cases/{case_id}/focus", path));
          const bare = before.issues.filter((i) => i.status !== "removed" && !i.terms.some((w) => w.ticked)).map((i) => i.number);
          if (bare.length > 0) {
            if (!(await askWithoutWords(bare))) return;
            goingOn = true;
          }
        } catch (err) {
          return setNotice(errorMessage(err));
        }
      }
      if (!(await dates.save())) return;
      if (!(await event.save())) return reload();
      try {
        const now: Focus = await unwrap(api.GET("/v1/cases/{case_id}/focus", path));
        const seen = attested(issues, dates.typed.start, dates.typed.end, event.typed);
        if (seen !== attested(now.issues, now.period?.start ?? "", now.period?.end ?? "", now.index_date ?? "")) return stale(sw("issues.changed_check"));
        const send = (without_words: boolean): Promise<Confirmed> =>
          unwrap(api.POST("/v1/cases/{case_id}/focus/confirm", { ...path, body: { seen: now.fingerprint, ...(without_words && { without_words }) } }));
        const out = await send(goingOn).catch(async (err: unknown) => {
          if (!(err instanceof ApiError && err.code === "no_words")) throw err;
          return (await askWithoutWords(err.extra.issues as number[])) ? send(true) : null;
        });
        if (!out) return reload(); // the dates typed are saved; nothing is confirmed
        setMustRead(mustReadChange(out));
        setSaved(true);
      } catch (err) {
        if (err instanceof ApiError && err.code === "focus_changed") return stale(sw("issues.changed_check"));
        if (err instanceof ApiError && err.code === "stale") return stale();
        if (err instanceof ApiError && (err.status === 422 || err.code === "no_issues") && !dates.typed.start) dates.ask(sw("issues.dates_needed"), "start");
        // a refusal this page has no words for comes from a newer release than the one it was loaded with
        else {
          const said = errorMessage(err);
          const unknown = err instanceof ApiError && err.status === 409 && err.code !== "no_issues" && said === t("errors.generic");
          setNotice(unknown ? t("app.route_error.body") : said);
        }
      }
      reload();
    });

  return (
    <div ref={page} className="av-page av-page--wide av-stack">
      <div>
        <h1>{t("screens.issues")}</h1>
        <p className="av-muted">{sw("issues.intro")}</p>
      </div>
      {focus.reading && (
        <Notice>
          <p>{sw(live.length > 0 ? "issues.reading_more" : "issues.reading")}</p>
        </Notice>
      )}
      {notice && (
        <Notice tone="error">
          <p>{notice}</p>
        </Notice>
      )}
      {focus.letter_failed && (
        <Notice tone="warning">
          <p>{sw("issues.letter_failed")}</p>
          <LinkButton variant="secondary" to={`/cases/${caseId}/questions`}>{sw("issues.off_back")}</LinkButton>
        </Notice>
      )}
      {focus.issues_to_find ? (
        <Notice tone="warning">
          <p>{sw(focus.issues.length === 0 && !focus.letter_failed ? "issues.find_none" : "issues.find_some")}</p>
          <Button variant="secondary" busy={finding.busy} onClick={find}>{sw("issues.find")}</Button>
        </Notice>
      ) : (
        focus.issues.length === 0 && !focus.reading && !focus.letter_failed && (
          <Notice>
            <p>{sw("issues.none")}</p>
            <LinkButton variant="secondary" to={`/cases/${caseId}/questions`}>{sw("issues.off_back")}</LinkButton>
          </Notice>
        )
      )}
      {unticked > 0 && (
        <Notice tone="warning">
          <p>{sw(allOut ? "issues.unticked_taken_out" : "issues.unticked_for_you", { count: unticked })}</p>
        </Notice>
      )}
      {unconfirmed && unticked === 0 && (
        <Notice tone="warning">
          <p>{sw(waitingWords)}</p>
        </Notice>
      )}
      {done && (
        <Notice tone="success">
          <p>{sw(allOut ? "issues.confirmed_none" : "issues.confirmed_done")}</p>
        </Notice>
      )}
      <ReadingDates caseId={caseId} dates={dates} fromEvent={!focus.period && !!focus.index_date} busy={confirming.busy} />
      <EventDate date={event} busy={confirming.busy} />
      {issues.map((issue) => (
        <IssueCard key={issue.id} caseId={caseId} issue={issue} suggestions={focus.ai_terms_available} onTick={ticks.tick} reload={reload} onStale={stale} stops={stops} />
      ))}
      {adding && <AddIssue caseId={caseId} stops={stops} onClose={() => setAdding(false)} onAdded={() => { setAdding(false); reload(); }} />}
      <p role="status">{saved && done && mustRead}</p>
      {waitingIssues > 0 && <p>{sw("issues.confirm_waiting", { count: waitingIssues })}</p>}
      <div className="av-row av-row--spread av-setup-footer">
        {!adding && <Button variant="secondary" onClick={() => setAdding(true)}>{sw("issues.add_issue")}</Button>}
        <span className="av-setup-count">
          {sw("issues.summary_issues", { count: live.length })} · {sw("issues.summary_words", { count: ticked })}
        </span>
        <strong role="status" className="av-setup-confirmed">{saved && done && sw("issues.saved")}</strong>
        {done ? (
          <>
            <Button variant="secondary" busy={confirming.busy} onClick={confirm}>{sw("issues.confirm")}</Button>
            <LinkButton arrow to={`/cases/${caseId}/preparing`}>{sw("issues.continue")}</LinkButton>
          </>
        ) : (
          <Button arrow busy={confirming.busy} disabled={allOut && focus.version === null} onClick={confirm}>{sw("issues.confirm")}</Button>
        )}
      </div>
    </div>
  );
}

/** The number of entries to read in full before and after a confirm; null when the server gave none to compare. */
function mustReadChange({ must_read_before: before, must_read_now: now }: Confirmed): string | null {
  if (before == null || now == null) return null;
  const n = (count: number) => formatNumber(count, null);
  return sw(before === now ? "issues.must_read_same" : "issues.must_read_changed", { count: now, total: n(now), before: n(before) });
}

/** Says that something typed is not saved yet, once Confirm has stopped at it. */
function Unsaved({ dirty, stops }: { dirty: boolean; stops: number }) {
  const [before] = useState(stops); // the box was opened after these
  if (!dirty || stops === before) return null;
  return (
    <Notice tone="warning">
      <p>{sw("issues.unsaved_draft")}</p>
    </Notice>
  );
}

/** A word the expert typed that counts for less on its own (the server says which): the screen says so beside it. */
const countsLess = (term: Term) => term.origin === "expert" && term.strength === "weak";

function IssueCard({ caseId, issue, suggestions, onTick, reload, onStale, stops }: { caseId: string; issue: Issue; suggestions: boolean; onTick: (term: Term, ticked: boolean) => Promise<void>; reload: () => void; onStale: () => void; stops: number }) {
  const [editing, setEditing] = useState(false);
  const [addingWord, setAddingWord] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const working = useBusy();
  const headingId = `setup-issue-${issue.id}`;
  const removed = issue.status === "removed";
  const reworded = issue.confirmed_text && issue.confirmed_text !== issue.text_verbatim;
  const base = { params: { path: { case_id: caseId } } };

  const trying = async (work: () => Promise<void>) => {
    setError(null);
    setMessage(null);
    try {
      await work();
    } catch (err) {
      if (err instanceof ApiError && err.code === "stale") return onStale();
      if (err instanceof ApiError && err.code === "word_too_long") return setError(sw("issues.word_too_long", { longest: Number(err.extra.longest) }));
      setError(errorMessage(err, { conflict: "setup.issues.word_exists" }));
    }
  };
  const attempt = (work: () => Promise<void>) => working.run(() => trying(work));
  const change = (body: Schemas["IssueUpdate"]) =>
    attempt(async () => {
      await unwrap(api.PATCH("/v1/cases/{case_id}/focus/issues/{issue_id}", { params: { path: { case_id: caseId, issue_id: issue.id } }, body, headers: ifMatch(versionTag(issue.version)) }));
      setEditing(false);
      reload();
    });
  const suggest = () =>
    attempt(async () => {
      const out = await unwrap(api.POST("/v1/cases/{case_id}/focus/suggest-terms", { ...base, body: { issue_id: issue.id } }));
      if (out.unavailable) setMessage(sw("issues.suggest_failed"));
      reload();
    });
  const addWord = (term: string) =>
    attempt(async () => {
      await unwrap(api.POST("/v1/cases/{case_id}/focus/issues/{issue_id}/terms", { params: { path: { case_id: caseId, issue_id: issue.id } }, body: { term } }));
      setAddingWord(false);
      reload();
    });

  return (
    <article aria-labelledby={headingId} className={`av-card av-stack${removed ? " av-setup-issue--removed" : ""}`}>
      <div className="av-row av-row--spread">
        <h2 id={headingId} className="av-setup-issue__number">{sw("issues.number", { number: issue.number })}</h2>
        {removed ? <strong className="av-muted">{sw("issues.removed")}</strong> : issue.status === "suggested" ? <strong className="av-setup-waiting">{sw("issues.waiting")}</strong> : <strong className="av-setup-confirmed">{sw("issues.confirmed")}</strong>}
      </div>
      {reworded ? (
        <>
          <p className="av-setup-text">{issue.confirmed_text}</p>
          <p className="av-small av-muted">{sw("issues.letter_says")}</p>
          <p className="av-setup-quote av-muted">{issue.text_verbatim}</p>
        </>
      ) : (
        <p className="av-setup-text">{issue.text_verbatim}</p>
      )}
      {issue.origin === "expert" && <p className="av-small av-muted">{sw("issues.you_added")}</p>}
      {issue.page != null && <p className="av-mono av-muted av-setup-ref">{sw("issues.from_page", { page: issue.page })}</p>}
      {!removed && (
        <div className="av-stack">
          {issue.terms.length > 0 && (
            <div>
              <h3>{sw("issues.words_title")}</h3>
              <p className="av-muted">{sw("issues.words_hint")}</p>
              <div className="av-setup-chips">
                {wordsOf(issue.terms).map(({ rows, ticked }) => {
                  const [term] = rows as [Term, ...Term[]];
                  const less = rows.every(countsLess);
                  const tickAll = async (on: boolean) => void (await Promise.all(rows.filter((r) => r.ticked !== on).map((r) => onTick(r, on))));
                  return (
                    <span key={term.id} className={`av-setup-word${ticked ? " av-setup-word--on" : ""}`}>
                      <Checkbox label={term.term} checked={ticked} aria-describedby={less ? `setup-word-${term.id}` : undefined} onChange={(e) => void trying(() => tickAll(e.target.checked))} />
                      {less && <span id={`setup-word-${term.id}`} className="av-muted">{sw("issues.word_counts_less")}</span>}
                    </span>
                  );
                })}
              </div>
            </div>
          )}
          {!issue.topic_covered && issue.terms.length === 0 && (
            <Notice tone="warning">
              <p><strong>{sw("issues.no_words")}</strong> {suggestions ? sw("issues.no_words_suggest") : sw("issues.no_words_hint")}</p>
            </Notice>
          )}
          {message && (
            <Notice>
              <p>{message}</p>
            </Notice>
          )}
          {addingWord && <AddWord stops={stops} busy={working.busy} onAdd={addWord} onCancel={() => setAddingWord(false)} />}
        </div>
      )}
      {editing && (
        <EditWording current={issue.confirmed_text ?? issue.text_verbatim} stops={stops} busy={working.busy} onSave={(text) => change({ text })} onCancel={() => setEditing(false)} />
      )}
      {error && (
        <Notice tone="error">
          <p>{error}</p>
        </Notice>
      )}
      <div className="av-row av-setup-issue__actions">
        {removed ? (
          <Button variant="secondary" busy={working.busy} onClick={() => change({ confirm: true })}>{sw("issues.put_back")}</Button>
        ) : (
          <>
            {suggestions && !issue.topic_covered && <Button variant="secondary" busy={working.busy} onClick={suggest}>{sw("issues.suggest")}</Button>}
            {!addingWord && <Button variant="secondary" onClick={() => setAddingWord(true)}>{sw("issues.add_word")}</Button>}
            {!editing && <Button variant="quiet" onClick={() => setEditing(true)}>{sw("issues.edit")}</Button>}
            <Button variant="quiet" busy={working.busy} onClick={() => change({ remove: true })}>{sw("issues.remove")}</Button>
          </>
        )}
      </div>
    </article>
  );
}

function EditWording({ current, stops, busy, onSave, onCancel }: { current: string; stops: number; busy: boolean; onSave: (text: string) => void; onCancel: () => void }) {
  const [wording, setWording] = useState(current);
  const dirty = wording.trim() !== current.trim();
  return (
    <form className="av-stack" data-unsaved={dirty || undefined} onSubmit={(e) => { e.preventDefault(); onSave(wording.trim()); }}>
      <TextArea label={sw("issues.your_wording")} rows={3} value={wording} onChange={(e) => setWording(e.target.value)} />
      <Unsaved dirty={dirty} stops={stops} />
      <div className="av-row">
        <Button type="submit" variant="secondary" busy={busy} disabled={!wording.trim()}>{sw("issues.save_wording")}</Button>
        <Button variant="quiet" onClick={onCancel}>{t("setup.cancel")}</Button>
      </div>
    </form>
  );
}

function AddWord({ stops, busy, onAdd, onCancel }: { stops: number; busy: boolean; onAdd: (term: string) => void; onCancel: () => void }) {
  const [term, setTerm] = useState("");
  return (
    <form className="av-row av-setup-addword" data-unsaved={!!term.trim() || undefined} onSubmit={(e) => { e.preventDefault(); onAdd(term.trim()); }}>
      <TextField name="term" label={sw("issues.your_word")} value={term} onChange={(e) => setTerm(e.target.value)} />
      <Unsaved dirty={!!term.trim()} stops={stops} />
      <Button type="submit" variant="secondary" busy={busy} disabled={!term.trim()}>{sw("issues.add_word_submit")}</Button>
      <Button variant="quiet" onClick={onCancel}>{t("setup.cancel")}</Button>
    </form>
  );
}

function AddIssue({ caseId, stops, onClose, onAdded }: { caseId: string; stops: number; onClose: () => void; onAdded: () => void }) {
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const saving = useBusy();
  const box = useRef<HTMLFormElement>(null);
  useEffect(() => {
    box.current?.querySelector("textarea")?.focus({ preventScroll: true });
    box.current?.scrollIntoView?.({ block: "nearest" }); // clear of the bar at the bottom (scroll-margin in setup.css)
  }, []);
  const submit = () =>
    saving.run(async () => {
      setError(null);
      try {
        await unwrap(api.POST("/v1/cases/{case_id}/focus/issues", { params: { path: { case_id: caseId } }, body: { text: text.trim() } }));
        onAdded();
      } catch (err) {
        setError(errorMessage(err));
      }
    });
  return (
    <form ref={box} className="av-card av-stack av-setup-addissue" data-unsaved={!!text.trim() || undefined} aria-label={sw("issues.add_issue")} onSubmit={(e) => { e.preventDefault(); void submit(); }}>
      <TextArea label={sw("issues.issue_text")} rows={3} value={text} onChange={(e) => setText(e.target.value)} />
      <Unsaved dirty={!!text.trim()} stops={stops} />
      {error && (
        <Notice tone="error">
          <p>{error}</p>
        </Notice>
      )}
      <div className="av-row">
        <Button type="submit" busy={saving.busy} disabled={!text.trim()}>{sw("issues.add_issue_submit")}</Button>
        <Button variant="quiet" onClick={onClose}>{t("setup.cancel")}</Button>
      </div>
    </form>
  );
}
