// S06b Issues in this case (decision 0039, flag `focus_filter`): each issue the letter raises, in its own words,
// with the related words we will look for. The expert ticks the words that help, adds their own issues and
// words, and confirms once. The server finds the issues and the words; the browser only shows them and sends
// what the expert did (rule 1: nothing is hidden, the issues only decide what comes first). The expert also sets the
// dates they will read in full (decision 0048); the server refuses a confirm without them.
import { useRef, useState } from "react";
import { useParams } from "react-router-dom";
import { t } from "../../foundation/i18n";
import { errorMessage } from "../../foundation/lib/errors";
import { useFocusChoice } from "../../foundation/lib/focus";
import { useOnCaseChange } from "../../foundation/lib/sse";
import { useResource } from "../../foundation/lib/useResource";
import { api, ApiError, ifMatch, unwrap, type Schemas } from "../../foundation/platform-client";
import { Button, Checkbox, LinkButton, LoadError, Loading, Notice, TextField, useBusy } from "../../foundation/ui";
import { TextArea, versionTag } from "./shared";
import { sw } from "./words";

type Issue = Schemas["FocusIssueOut"];
type Term = Schemas["IssueTermOut"];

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
          <p>{sw(choice.data.case_choice === false ? "issues.off" : "issues.never_on")}</p>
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

function IssuesView({ caseId, focus, reload }: { caseId: string; focus: Schemas["FocusOut"]; reload: () => void }) {
  const [notice, setNotice] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const confirming = useBusy();
  const dates = useReadingDates(focus.period);
  const live = focus.issues.filter((i) => i.status !== "removed");
  const ticked = live.reduce((n, i) => n + i.terms.filter((w) => w.ticked).length, 0);
  // The server compares what a confirm would record with the last confirmed version: only a confirm puts a change in force.
  // Without the dates to read in full a version confirmed earlier must be confirmed again (decision 0048).
  const done = focus.version !== null && focus.period !== null && !focus.pending_changes && live.length > 0 && live.every((i) => i.status !== "suggested");
  const unconfirmed = focus.version !== null && focus.pending_changes && live.length > 0;

  const stale = () => {
    setNotice(sw("issues.changed"));
    reload();
  };
  const confirm = () =>
    confirming.run(async () => {
      setNotice(null);
      if (dates.unsaved) return dates.ask(sw("issues.dates_unsaved"));
      try {
        await unwrap(api.POST("/v1/cases/{case_id}/focus/confirm", { params: { path: { case_id: caseId } } }));
        reload();
      } catch (err) {
        if (err instanceof ApiError && err.code === "stale") return stale();
        if (err instanceof ApiError && err.status === 422 && !focus.period) return dates.ask(sw("issues.dates_needed"));
        setNotice(errorMessage(err));
      }
    });

  return (
    <div className="av-page av-page--wide av-stack">
      <div>
        <h1>{sw("issues.title")}</h1>
        <p className="av-muted">{sw("issues.intro")}</p>
      </div>
      {focus.reading && (
        <Notice>
          <p>{sw("issues.reading")}</p>
        </Notice>
      )}
      {notice && (
        <Notice tone="error">
          <p>{notice}</p>
        </Notice>
      )}
      {focus.issues.length === 0 && !focus.reading && (
        <Notice>
          <p>{sw("issues.none")}</p>
        </Notice>
      )}
      {unconfirmed && (
        <Notice tone="warning">
          <p>{sw("issues.pending")}</p>
        </Notice>
      )}
      {done && (
        <Notice tone="success">
          <p>{sw("issues.confirmed_done")}</p>
        </Notice>
      )}
      <ReadingDates caseId={caseId} dates={dates} fromEvent={!focus.period && !!focus.index_date} reload={reload} />
      <EventDate caseId={caseId} saved={focus.index_date ?? ""} reload={reload} />
      {focus.issues.map((issue) => (
        <IssueCard key={issue.id} caseId={caseId} issue={issue} suggestions={focus.ai_terms_available} reload={reload} onStale={stale} />
      ))}
      {adding && <AddIssue caseId={caseId} onClose={() => setAdding(false)} onAdded={() => { setAdding(false); reload(); }} />}
      <div className="av-row av-row--spread av-setup-footer">
        {!adding && <Button variant="secondary" onClick={() => setAdding(true)}>{sw("issues.add_issue")}</Button>}
        <span className="av-setup-count">
          {sw("issues.summary_issues", { count: live.length })} · {sw("issues.summary_words", { count: ticked })}
        </span>
        {done ? (
          <>
            <Button variant="secondary" busy={confirming.busy} onClick={confirm}>{sw("issues.confirm")}</Button>
            <LinkButton arrow to={`/cases/${caseId}/preparing`}>{sw("issues.continue")}</LinkButton>
          </>
        ) : (
          <Button arrow busy={confirming.busy} disabled={live.length === 0} onClick={confirm}>{sw("issues.confirm")}</Button>
        )}
      </div>
    </div>
  );
}

/** The two days as typed, beside the saved ones, with the message to show about them. */
function useReadingDates(period: Schemas["FocusOut"]["period"]) {
  const saved = { start: period?.start ?? "", end: period?.end ?? "" };
  const [typed, setTyped] = useState(saved);
  const [seen, setSeen] = useState(saved);
  const [error, setError] = useState<string | null>(null);
  const form = useRef<HTMLFormElement>(null);
  const differs = (a: typeof saved, b: typeof saved) => a.start !== b.start || a.end !== b.end;
  if (differs(saved, seen)) {
    // a reload brought different saved dates: show them (a reload with the same dates leaves what is typed alone)
    setSeen(saved);
    setTyped(saved);
  }
  const ask = (message: string) => {
    setError(message);
    form.current?.querySelector("input")?.focus();
  };
  return { typed, setTyped, unsaved: differs(typed, saved), error, setError, ask, form };
}

/** The first and last day the expert reads in full (decision 0048). Only the server checks them. */
function ReadingDates({ caseId, dates, fromEvent, reload }: { caseId: string; dates: ReturnType<typeof useReadingDates>; fromEvent: boolean; reload: () => void }) {
  const { typed, setTyped, unsaved, error, setError, ask, form } = dates;
  const saving = useBusy();
  const save = () =>
    saving.run(async () => {
      if (!typed.start || !typed.end) return ask(sw("issues.dates_both"));
      setError(null);
      try {
        await unwrap(api.PUT("/v1/cases/{case_id}/focus/period", { params: { path: { case_id: caseId } }, body: typed }));
        reload();
      } catch (err) {
        ask(err instanceof ApiError && err.status === 422 ? sw("issues.dates_invalid") : errorMessage(err));
      }
    });
  return (
    <form ref={form} noValidate aria-labelledby="setup-reading-dates" className="av-card av-stack" onSubmit={(e) => { e.preventDefault(); void save(); }}>
      <h2 id="setup-reading-dates">{sw("issues.dates_title")}</h2>
      {fromEvent && (
        <Notice tone="warning">
          <p>{sw("issues.dates_from_event")}</p>
        </Notice>
      )}
      <p>{sw("issues.dates_lead")}</p>
      <ul>
        <li>{sw("issues.dates_inside")}</li>
        <li>{sw("issues.dates_undated")}</li>
        <li>{sw("issues.dates_kinds")}</li>
      </ul>
      <p>{sw("issues.dates_rest")}</p>
      {error && (
        <Notice tone="error">
          <p>{error}</p>
        </Notice>
      )}
      <div className="av-setup-two">
        <TextField label={sw("issues.dates_first")} name="period_start" type="date" value={typed.start} onChange={(e) => setTyped({ ...typed, start: e.currentTarget.value })} />
        <TextField label={sw("issues.dates_last")} name="period_end" type="date" value={typed.end} onChange={(e) => setTyped({ ...typed, end: e.currentTarget.value })} />
      </div>
      <div>
        <Button type="submit" variant="secondary" busy={saving.busy} disabled={!unsaved}>{sw("issues.dates_save")}</Button>
      </div>
    </form>
  );
}

/** One optional date: when given, the records from the days around it are always shown. Only the server checks it (not in the future). */
function EventDate({ caseId, saved, reload }: { caseId: string; saved: string; reload: () => void }) {
  const [value, setValue] = useState(saved);
  const [seen, setSeen] = useState(saved);
  if (saved !== seen) {
    // a reload brought a different saved date: show it (a reload with the same date leaves what is typed alone)
    setSeen(saved);
    setValue(saved);
  }
  const [error, setError] = useState<string | null>(null);
  const saving = useBusy();
  const save = () =>
    saving.run(async () => {
      setError(null);
      try {
        await unwrap(api.PUT("/v1/cases/{case_id}/focus/index-date", { params: { path: { case_id: caseId } }, body: { index_date: value || null } }));
        reload();
      } catch (err) {
        setError(err instanceof ApiError && err.status === 422 ? sw("issues.date_invalid") : errorMessage(err));
      }
    });
  return (
    <form className="av-card av-stack av-setup-eventdate" onSubmit={(e) => { e.preventDefault(); void save(); }}>
      <TextField label={sw("issues.date_label")} hint={sw("issues.date_hint")} error={error ?? undefined} name="index_date" type="date" value={value} onChange={(e) => setValue(e.currentTarget.value)} />
      <div>
        <Button type="submit" variant="secondary" busy={saving.busy} disabled={value === saved}>{sw("issues.date_save")}</Button>
      </div>
    </form>
  );
}

function IssueCard({ caseId, issue, suggestions, reload, onStale }: { caseId: string; issue: Issue; suggestions: boolean; reload: () => void; onStale: () => void }) {
  const [editing, setEditing] = useState(false);
  const [wording, setWording] = useState(issue.confirmed_text ?? issue.text_verbatim);
  const [addingWord, setAddingWord] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const working = useBusy();
  const headingId = `setup-issue-${issue.id}`;
  const removed = issue.status === "removed";
  const reworded = issue.confirmed_text && issue.confirmed_text !== issue.text_verbatim;
  const base = { params: { path: { case_id: caseId } } };

  const attempt = (work: () => Promise<void>) =>
    working.run(async () => {
      setError(null);
      setMessage(null);
      try {
        await work();
      } catch (err) {
        if (err instanceof ApiError && err.code === "stale") return onStale();
        setError(errorMessage(err, { conflict: "setup.issues.word_exists" }));
      }
    });
  const change = (body: Schemas["IssueUpdate"]) =>
    attempt(async () => {
      await unwrap(api.PATCH("/v1/cases/{case_id}/focus/issues/{issue_id}", { params: { path: { case_id: caseId, issue_id: issue.id } }, body, headers: ifMatch(versionTag(issue.version)) }));
      setEditing(false);
      reload();
    });
  const tick = (term: Term, ticked: boolean) =>
    attempt(async () => {
      await unwrap(api.PATCH("/v1/cases/{case_id}/focus/terms/{term_id}", { params: { path: { case_id: caseId, term_id: term.id } }, body: { ticked }, headers: ifMatch(versionTag(term.version)) }));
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
                {issue.terms.map((term) => (
                  <span key={term.id} className={`av-setup-word${term.ticked ? " av-setup-word--on" : ""}`}>
                    <Checkbox label={term.term} checked={term.ticked} disabled={working.busy} onChange={(e) => void tick(term, e.target.checked)} />
                  </span>
                ))}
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
          {addingWord && <AddWord busy={working.busy} onAdd={addWord} onCancel={() => setAddingWord(false)} />}
        </div>
      )}
      {editing && (
        <form className="av-stack" onSubmit={(e) => { e.preventDefault(); void change({ text: wording.trim() }); }}>
          <TextArea label={sw("issues.your_wording")} rows={3} value={wording} onChange={(e) => setWording(e.target.value)} />
          <div className="av-row">
            <Button type="submit" variant="secondary" busy={working.busy} disabled={!wording.trim()}>{sw("issues.save_wording")}</Button>
            <Button variant="quiet" onClick={() => setEditing(false)}>{t("setup.cancel")}</Button>
          </div>
        </form>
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
            {!editing && <Button variant="quiet" onClick={() => { setWording(issue.confirmed_text ?? issue.text_verbatim); setEditing(true); }}>{sw("issues.edit")}</Button>}
            <Button variant="quiet" busy={working.busy} onClick={() => change({ remove: true })}>{sw("issues.remove")}</Button>
          </>
        )}
      </div>
    </article>
  );
}

function AddWord({ busy, onAdd, onCancel }: { busy: boolean; onAdd: (term: string) => void; onCancel: () => void }) {
  const [term, setTerm] = useState("");
  return (
    <form className="av-row av-setup-addword" onSubmit={(e) => { e.preventDefault(); onAdd(term.trim()); }}>
      <TextField name="term" label={sw("issues.your_word")} value={term} onChange={(e) => setTerm(e.target.value)} />
      <Button type="submit" variant="secondary" busy={busy} disabled={!term.trim()}>{sw("issues.add_word_submit")}</Button>
      <Button variant="quiet" onClick={onCancel}>{t("setup.cancel")}</Button>
    </form>
  );
}

function AddIssue({ caseId, onClose, onAdded }: { caseId: string; onClose: () => void; onAdded: () => void }) {
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const saving = useBusy();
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
    <form className="av-card av-stack av-setup-addissue" aria-label={sw("issues.add_issue")} onSubmit={(e) => { e.preventDefault(); void submit(); }}>
      <TextArea label={sw("issues.issue_text")} rows={3} value={text} onChange={(e) => setText(e.target.value)} />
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
