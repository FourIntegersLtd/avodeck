// S05 A quick check before you start: the pack's conflict questions (a yes needs a few words), the
// paragraph the answers add to the report, whether the profile's roles cover the case period, the balance
// of sides, declaring something new mid-case, and stepping back (which needs the code: rule 10).
import { useEffect, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { t } from "../../foundation/i18n";
import { formatList } from "../../foundation/i18n/dates";
import { errorMessage } from "../../foundation/lib/errors";
import { useStepUp } from "../../foundation/lib/stepUp";
import { useResource } from "../../foundation/lib/useResource";
import { api, unwrap, type Schemas } from "../../foundation/platform-client";
import { Button, Callout, ChoicePills, Dialog, LoadError, Loading, Notice, SectionIcon, TextLink, useBusy } from "../../foundation/ui";
import { NoteView, TextArea } from "./shared";
import { sw } from "./words";

type Answer = { answer: "yes" | "no" | null; detail: string };

export function Conflicts() {
  const { caseId = "" } = useParams();
  const path = { params: { path: { case_id: caseId } } };
  const found = useResource(async () => {
    return unwrap(api.GET("/v1/cases/{case_id}/conflicts", path));
  }, [caseId]);
  if (found.error) return <div className="av-page"><LoadError onRetry={found.reload} /></div>;
  if (!found.data) return <div className="av-page"><Loading /></div>;
  return <ConflictsView caseId={caseId} initial={found.data} />;
}

function ConflictsView({ caseId, initial }: { caseId: string; initial: Schemas["Conflicts"] }) {
  const navigate = useNavigate();
  const stepUp = useStepUp();
  const path = { params: { path: { case_id: caseId } } };
  const [state, setState] = useState(initial);
  const [answers, setAnswers] = useState<Record<string, Answer>>(
    Object.fromEntries(initial.questions.map((q) => [q.key, { answer: q.answer, detail: q.detail ?? "" }])),
  );
  // The boxes the last attempt found missing: a box opened since then is not red before anyone has typed in it.
  const [attempt, setAttempt] = useState<{ unanswered: string[]; bare: string[] }>({ unanswered: [], bare: [] });
  const questions = useRef<HTMLElement>(null);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<Schemas["NoteDraft"] | null>(null);
  const [leaving, setLeaving] = useState(false);
  const [reason, setReason] = useState("");
  const [withdrawn, setWithdrawn] = useState(false);
  const stepping = useBusy();
  const pack = useResource(() => unwrap(api.GET("/v1/cases/{case_id}/pack", path)), [caseId]);
  const subject = pack.data?.vocabulary.subject;
  // Without the pack's word the line is still shown, in words that name no party.
  const word = typeof subject === "string" ? subject : "";
  const matchKey = word ? "conflicts.checked_match" : "conflicts.checked_match_unnamed";
  const noneKey = word ? "conflicts.checked_none" : "conflicts.checked_none_unnamed";
  const preparing = useResource(async () => (await unwrap(api.GET("/v1/cases/{case_id}/process", path))).job, [caseId]);
  const job = preparing.data && ["queued", "running"].includes(preparing.data.status) ? preparing.data : null;

  const needsDetail = (q: Schemas["ConflictQuestion"]) => {
    const a = answers[q.key];
    return q.detail_required && a?.answer === "yes" && !a.detail.trim();
  };
  const unsaved = state.questions.some((q) => {
    const a = answers[q.key];
    return a?.answer !== q.answer || (a?.answer === "yes" && a.detail.trim() !== (q.detail ?? ""));
  });
  useEffect(() => {
    const first = state.questions.find((q) => attempt.unanswered.includes(q.key) || attempt.bare.includes(q.key));
    if (!first) return;
    const row = questions.current?.querySelector(`[data-question="${first.key}"]`);
    row?.querySelector<HTMLElement>(attempt.unanswered.includes(first.key) ? "input" : "textarea")?.focus();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- focus moves once per attempt
  }, [attempt]);
  /** Checks and saves the answers if they changed; false means something needs the expert's attention. */
  const save = async (): Promise<Schemas["Conflicts"] | null> => {
    setError(null);
    if (!unsaved && state.complete) return state;
    const unanswered = state.questions.filter((q) => !answers[q.key]?.answer).map((q) => q.key);
    const bare = state.questions.filter(needsDetail).map((q) => q.key);
    setAttempt({ unanswered, bare });
    if (unanswered.length) {
      setError(t("setup.conflicts.answer_all"));
      return null;
    }
    if (bare.length) return null;
    const body = {
      answers: state.questions.map((q) => {
        const a = answers[q.key]!;
        const detail = a.answer === "yes" ? a.detail.trim() : "";
        return detail ? { key: q.key, answer: a.answer!, detail } : { key: q.key, answer: a.answer! };
      }),
    };
    try {
      const saved = await unwrap(api.PUT("/v1/cases/{case_id}/conflicts", { ...path, body }));
      setState(saved);
      return saved;
    } catch (err) {
      setError(errorMessage(err, { invalid: "setup.conflicts.invalid" }));
      return null;
    }
  };
  /** One action: save what changed, declare it, then move on (or show the note when declaring a change). */
  const declare = async (moveOn: boolean) => {
    const saved = await save();
    if (!saved) return;
    if (moveOn && saved.declared_at && !saved.changed_since_declared) {
      navigate(`/cases/${caseId}/questions`);
      return;
    }
    try {
      const done = await unwrap(api.POST("/v1/cases/{case_id}/conflicts/declare", path));
      if (moveOn) {
        navigate(`/cases/${caseId}/questions`);
        return;
      }
      setState({ ...saved, declared_at: done.declared_at, outcome: done.outcome, changed_since_declared: false });
      setNote(done.note);
    } catch (err) {
      setError(errorMessage(err, { invalid: "setup.conflicts.answer_all" }));
    }
  };
  const stepBack = async () => {
    setLeaving(false);
    setError(null);
    try {
      const done = await stepUp(() => unwrap(api.POST("/v1/cases/{case_id}/withdraw", { ...path, body: { reason: reason.trim() } })));
      if (!done) return;
      setWithdrawn(true);
      setNote(done.note);
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  return (
    <div className="av-page av-page--narrow av-stack">
      <div className="av-stack av-setup-heading">
        {job && <span className="av-setup-eyebrow">{t("setup.conflicts.eyebrow")}</span>}
        <h1>{t("setup.conflicts.title")}</h1>
        <p className="av-muted av-setup-lead">{t("setup.conflicts.intro", { count: state.questions.length })}</p>
        {state.other_cases.checked > 0 && (
          <p className="av-muted av-setup-lead">
            {state.other_cases.matches > 0
              ? sw(matchKey, { count: state.other_cases.matches, subject: word })
              : sw(noneKey, {
                  subject: word,
                  count: state.other_cases.checked,
                  places: formatList(state.other_cases.organisations, null),
                })}
          </p>
        )}
      </div>
      {job && (
        <div className="av-stack">
          <progress className="av-setup-progress" max={100} {...(job.pct != null ? { value: job.pct } : {})} aria-label={preparingText(job)} />
          <TextLink className="av-setup-preparing" to={`/cases/${caseId}/preparing`}>
            {preparingText(job)}
          </TextLink>
        </div>
      )}
      {state.warnings.map((key) => (
        <Callout
          key={key}
          title={t(key)}
          icon={
            <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" aria-hidden="true" focusable="false">
              <circle cx="12" cy="12" r="9" />
              <path d="M12 7v6M12 16.5v.5" />
            </svg>
          }
        />
      ))}
      {withdrawn && (
        <Notice tone="success">
          <p>{t("setup.withdraw.done")}</p>
        </Notice>
      )}
      <section ref={questions} aria-labelledby="setup-conflict-questions" className="av-card av-stack av-setup-qs">
        <SectionIcon glyph="question" />
        <h3 id="setup-conflict-questions">{t("setup.conflicts.questions")}</h3>
        <p className="av-muted">{sw("conflicts.answered", { done: state.questions.filter((q) => answers[q.key]?.answer).length, total: state.questions.length })}</p>
        {state.questions.map((q) => {
          const a = answers[q.key] ?? { answer: null, detail: "" };
          return (
            <div key={q.key} data-question={q.key} className="av-setup-q av-stack">
              <div className="av-setup-qrow">
                <p className="av-setup-qrow__text" aria-hidden="true">
                  {q.text}
                </p>
                <ChoicePills
                  label={q.text}
                  hideLabel
                  name={`conflict-${q.key}`}
                  value={a.answer}
                  onChange={(v) => setAnswers({ ...answers, [q.key]: { ...a, answer: v as "yes" | "no" } })}
                  options={[
                    { value: "yes", label: t("setup.yes") },
                    { value: "no", label: t("setup.no") },
                  ]}
                />
              </div>
              {a.answer === "yes" && (
                <TextArea
                  label={t("setup.conflicts.detail")}
                  rows={3}
                  value={a.detail}
                  error={attempt.bare.includes(q.key) && needsDetail(q) ? t("setup.conflicts.detail_needed") : undefined}
                  onChange={(e) => setAnswers({ ...answers, [q.key]: { ...a, detail: e.target.value } })}
                />
              )}
            </div>
          );
        })}
        {error && !(error === t("setup.conflicts.answer_all") && state.questions.every((q) => answers[q.key]?.answer)) && (
          <Notice tone="error">
            <p>{error}</p>
          </Notice>
        )}
      </section>
      {state.coverage_question && (
        <div className="av-card av-stack">
          <h3>{sw("conflicts.from_profile_title")}</h3>
          <CoverageRow question={state.coverage_question} status={state.coverage.status} />
        </div>
      )}
      {state.paragraph && (
        <section aria-labelledby="setup-conflict-paragraph" className="av-card av-stack">
          <SectionIcon glyph="page" />
          <h3 id="setup-conflict-paragraph">{t("setup.conflicts.paragraph")}</h3>
          <p className="av-setup-quote">{state.paragraph}</p>
        </section>
      )}
      {note && <NoteView note={note} onClose={() => setNote(null)} />}
      <div className="av-row av-row--spread av-setup-actions">
        <span />
        {!withdrawn && state.declared_at && (
          <div>
            <Button variant="secondary" onClick={() => declare(false)}>
              {t("setup.conflicts.declare_change")}
            </Button>
            <p className="av-muted">{t("setup.conflicts.declare_change_help")}</p>
          </div>
        )}
        {!withdrawn && !state.declared_at && (
          <Button arrow onClick={() => declare(true)}>
            {t("setup.conflicts.confirm")}
          </Button>
        )}
      </div>
      {!withdrawn && (
        <div>
          <Button variant="outline" className="av-setup-stepback" busy={stepping.busy} onClick={() => setLeaving(true)}>
            {t("setup.withdraw.open")}
          </Button>
          <p className="av-muted">{t("setup.withdraw.open_help")}</p>
        </div>
      )}
      {leaving && (
        <Dialog title={t("setup.withdraw.open")} onClose={() => setLeaving(false)}>
          <form
            className="av-stack"
            onSubmit={(e) => {
              e.preventDefault();
              void stepping.run(stepBack);
            }}
          >
            <p>{t("setup.withdraw.intro")}</p>
            <TextArea label={t("setup.withdraw.reason")} rows={3} required value={reason} onChange={(e) => setReason(e.target.value)} />
            <div className="av-row">
              <Button type="submit" variant="danger" disabled={!reason.trim()}>
                {t("setup.withdraw.confirm")}
              </Button>
              <Button variant="secondary" onClick={() => setLeaving(false)}>
                {t("setup.cancel")}
              </Button>
            </div>
          </form>
        </Dialog>
      )}
    </div>
  );
}

/** How long the bundle still needs, in words. */
const preparingText = (job: { eta_seconds: number | null }) =>
  job.eta_seconds != null ? t("setup.conflicts.preparing", { count: Math.max(1, Math.ceil(job.eta_seconds / 60)) }) : t("setup.conflicts.preparing_unknown");

/** The specialty's role-coverage question, answered from the profile rather than asked again. */
function CoverageRow({ question, status }: { question: string; status: Schemas["Coverage"]["status"] }) {
  const answer = status === "covered" ? "yes" : status === "partial" ? "partial" : status === "none" ? "no" : "unknown";
  const pill = (key: string, selected: boolean) => (
    <span key={key} className={`av-pill${selected ? " av-pill--selected" : ""}`}>
      {t(`setup.conflicts.coverage.${key}`)}
    </span>
  );
  return (
    <div role="group" aria-label={question} className="av-setup-q">
      <div className="av-setup-qrow">
        <p className="av-setup-qrow__text">
          {question}
          <span className="av-muted av-setup-row__source">{t("setup.conflicts.from_profile")}</span>
        </p>
        {answer === "yes" || answer === "no" ? (
          <span className="av-pill-group">{[pill("yes", answer === "yes"), pill("no", answer === "no")]}</span>
        ) : (
          <span className="av-setup-answer">{t(`setup.conflicts.coverage.${answer}`)}</span>
        )}
      </div>
    </div>
  );
}
