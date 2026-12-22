// "Send to Points against" (U-049): which question and which side, then the write slice makes the point.
// The sides' words come from the case's pack; the questions are the confirmed ones, listed by the server.
import { useEffect, useState } from "react";
import { errorMessage } from "../../foundation/lib/errors";
import { api, ApiError, unwrap, type Schemas } from "../../foundation/platform-client";
import { Button, ChoicePills, Dialog, LinkButton, LoadError, Loading } from "../../foundation/ui";
import { w } from "./words";

export function AgainstDialog({
  caseId,
  factId,
  sides,
  onClose,
  onAdded,
}: {
  caseId: string;
  factId: string;
  sides: Schemas["CasePack"]["point_sides"];
  onClose: () => void;
  /** The point exists now (made just now, or already there). */
  onAdded: (already: boolean) => void;
}) {
  const [questions, setQuestions] = useState<Schemas["QuestionOut"][] | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [again, setAgain] = useState(0);
  const [question, setQuestion] = useState<string | null>(null);
  const [side, setSide] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let live = true;
    setLoadFailed(false);
    void unwrap(api.GET("/v1/cases/{case_id}/questions", { params: { path: { case_id: caseId }, query: { answerable: true } } }))
      .then((got) => {
        if (!live) return;
        setQuestions(got.questions);
        if (got.questions.length === 1) setQuestion(got.questions[0]!.id);
      })
      .catch(() => live && setLoadFailed(true));
    return () => {
      live = false;
    };
  }, [caseId, again]);

  async function send() {
    if (busy) return;
    if (!question || !side) return setProblem(w("against.choose_both"));
    setBusy(true);
    setProblem(null);
    try {
      // until regenerated: the path and body are typed by hand
      const post = api.POST as unknown as (path: string, init: object) => ReturnType<typeof api.POST>;
      await unwrap(post("/v1/cases/{case_id}/points/from-fact", { params: { path: { case_id: caseId } }, body: { fact_id: factId, question_id: question, side } }));
      onAdded(false);
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) return onAdded(true);
      setProblem(errorMessage(error));
      setBusy(false);
    }
  }

  return (
    <Dialog title={w("fact.points_against")} onClose={onClose}>
      {loadFailed ? (
        <LoadError onRetry={() => setAgain((n) => n + 1)} />
      ) : questions === null ? (
        <Loading />
      ) : questions.length === 0 ? (
        <>
          <p>{w("against.no_questions")}</p>
          <LinkButton to={`/cases/${caseId}/questions`}>{w("against.to_questions")}</LinkButton>
        </>
      ) : (
        <>
          <ChoicePills label={w("against.question")} value={question} onChange={setQuestion} options={questions.map((q) => ({ value: q.id, label: `${q.number}. ${q.short_title}` }))} />
          <ChoicePills label={w("against.side")} value={side} onChange={setSide} options={sides.map((s) => ({ value: s.code!, label: s.label! }))} />
          {problem && <p role="alert">{problem}</p>}
          <div className="rd-actions">
            <Button busy={busy} onClick={() => void send()}>{w("against.send")}</Button>
          </div>
        </>
      )}
      <Button variant="outline" onClick={onClose}>{w("against.cancel")}</Button>
    </Dialog>
  );
}
