// S06 What you've been asked: each question and assumption in the letter's own words (rule 1: the AI only
// finds them). The expert confirms each, may reword one (the letter's words stay on show), sets the kind of
// question from the pack, flags a question outside their field (with a note to draft), or confirms all.
import { useEffect, useRef, useState, type ReactNode } from "react";
import { useParams } from "react-router-dom";
import { humanise, t } from "../../foundation/i18n";
import { errorMessage } from "../../foundation/lib/errors";
import { useConfirm } from "../../foundation/lib/confirm";
import { useFocusChoice } from "../../foundation/lib/focus";
import { useOnCaseChange } from "../../foundation/lib/sse";
import { useResource } from "../../foundation/lib/useResource";
import { api, ApiError, ifMatch, unwrap, type Schemas } from "../../foundation/platform-client";
import { Button, Checkbox, LinkButton, PageViewer, LoadError, Loading, Notice, QChip, StaleChoice, TextLink, useBusy } from "../../foundation/ui";
import { TextField } from "../../foundation/ui";
import { FocusSwitch } from "./FocusSwitch";
import { NoteView, Select, TextArea, versionTag, type Option } from "./shared";
import { sw } from "./words";

type QuestionItem = Schemas["QuestionOut"];
type AssumptionItem = Schemas["AssumptionOut"];

export function Questions() {
  const { caseId = "" } = useParams();
  const path = { params: { path: { case_id: caseId } } };
  const found = useResource(async () => {
    const [asked, pack] = await Promise.all([unwrap(api.GET("/v1/cases/{case_id}/questions", path)), unwrap(api.GET("/v1/cases/{case_id}/pack", path))]);
    return { asked, pack };
  }, [caseId]);
  const { reload } = found;
  const reading = found.data?.asked.reading ?? false;
  useOnCaseChange(reading ? caseId : null, reload);
  if (found.error) return <div className="av-page"><LoadError onRetry={found.reload} /></div>;
  if (!found.data) return <div className="av-page"><Loading /></div>;
  return <QuestionsView key={found.data.asked.version_no} caseId={caseId} asked={found.data.asked} pack={found.data.pack} reload={reload} />;
}

function QuestionsView({ caseId, asked, pack, reload }: { caseId: string; asked: Schemas["Questions"]; pack: Schemas["CasePack"]; reload: () => void }) {
  const [questions, setQuestions] = useState(asked.questions);
  const [assumptions, setAssumptions] = useState(asked.assumptions);
  const [note, setNote] = useState<Schemas["NoteDraft"] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    setQuestions(asked.questions);
    setAssumptions(asked.assumptions);
  }, [asked]);
  const party = pack.instructing_party_types[0]?.label ?? "";
  const kinds: Option[] = pack.question_types.map((q) => ({ value: String(q.key), label: t(String(q.label_key ?? ""), {}, humanise(String(q.key))) }));
  const { total, confirmed_count: done } = asked;
  const path = { params: { path: { case_id: caseId } } };
  const [adding, setAdding] = useState(false);
  const goToPage = (n: number | null | undefined) => {
    if (!n) return;
    const el = document.getElementById(`letter-page-${n}`);
    const pane = el?.closest<HTMLElement>("[data-letter-pane]");
    if (el && pane) pane.scrollTo?.({ top: el.offsetTop - pane.offsetTop, behavior: "smooth" });
  };
  // The Issues step follows only while focused review is on for the case: the staff flag and the expert's choice, as the server says.
  const choice = useFocusChoice(caseId);
  const issuesNext = choice.data?.on === true;
  const noLetter = asked.version_no == null;
  // A letter not read yet (it waits for a name, was blocked or has no file) holds no "none": the warnings above say why.
  const empty = total === 0 && !asked.reading && !asked.read_failed && !asked.unread && !asked.warnings.includes("setup.questions.warning.letter_without_file");

  const confirmAll = async () => {
    setError(null);
    try {
      await unwrap(api.POST("/v1/cases/{case_id}/questions/confirm-all", path));
      reload();
    } catch (err) {
      if (err instanceof ApiError && err.code === "stale") reload();
      setError(
        errorMessage(err, {
          stale: "setup.questions.changed",
          letter_not_read: "setup.questions.letter_not_read",
          letter_blocked: "setup.questions.warning.letter_blocked",
        }),
      );
    }
  };
  const readAgain = async () => {
    setError(null);
    try {
      await unwrap(api.POST("/v1/cases/{case_id}/questions/read-again", path));
      reload();
    } catch (err) {
      setError(errorMessage(err));
    }
  };
  const draft = async (questionId: string) => {
    setError(null);
    try {
      setNote(await unwrap(api.POST("/v1/cases/{case_id}/instructing-party-notes/draft", { ...path, body: { topic: "outside_expertise", question_ids: [questionId] } })));
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  const confirm = useConfirm();
  const askRemove = async (target: QuestionItem) => {
    const yes = await confirm({
      title: sw("questions.delete_title", { number: target.number }),
      message: sw("questions.delete_message"),
      confirmLabel: sw("questions.delete_yes"),
      cancelLabel: sw("questions.delete_keep"),
      danger: true,
    });
    if (yes) await remove(target);
  };
  const remove = async (target: QuestionItem) => {
    setError(null);
    try {
      await unwrap(api.DELETE("/v1/cases/{case_id}/questions/{question_id}", { params: { path: { case_id: caseId, question_id: target.id } }, headers: ifMatch(versionTag(target.version)) }));
      setNote(null);
    } catch (err) {
      setError(errorMessage(err, { stale: "setup.questions.changed", question_has_writing: "setup.questions.delete_has_writing" }));
    }
    reload();
  };

  return (
    <div className="av-page av-page--wide av-stack">
      <div className="av-row av-row--spread av-setup-title">
        <div>
          <h1>{t("setup.questions.title")}</h1>
          <p className="av-muted">{t("setup.questions.intro")}</p>
        </div>
        {total > 0 && (
          <strong className="av-setup-count">
            {assumptions.length > 0 ? sw("questions.progress_all", { done, total }) : t("setup.questions.progress", { done, total })}
          </strong>
        )}
      </div>
      <FocusSwitch caseId={caseId} choice={choice} />
      {asked.warnings.map((key) => (
        <Notice key={key} tone="warning">
          <p>{t(key)}</p>
          {key === "setup.questions.warning.rejected" && (
            <Button variant="quiet" onClick={() => goToPage(1)}>
              {t("setup.questions.read_letter")}
            </Button>
          )}
        </Notice>
      ))}
      {asked.read_failed && (
        <div>
          <Button onClick={() => readAgain()}>{t("setup.questions.read_again")}</Button>
        </div>
      )}
      {asked.reading && (
        <Notice>
          <p>{t("setup.questions.reading")}</p>
        </Notice>
      )}
      {asked.locked && (
        <Notice tone="success">
          <p>{t("setup.questions.locked")}</p>
        </Notice>
      )}
      {error && (
        <Notice tone="error">
          <p>{error}</p>
        </Notice>
      )}
      <div className="av-setup-split">
      <LetterPane caseId={caseId} versionId={asked.instruction_version_id ?? null} />
      <div className="av-stack">
      {empty && (
        <Notice>
          <p>{t(noLetter ? "setup.questions.no_letter" : "setup.questions.no_questions")}</p>
          {noLetter && <LinkButton variant="secondary" to={`/cases/${caseId}/details`} state={{ at: "setup-letter" }}>{t("setup.questions.no_letter_add")}</LinkButton>}
        </Notice>
      )}
      {questions.length > 0 && <h3>{t("setup.questions.questions")}</h3>}
      {questions.map((q, i) => (
        <ItemCard
          key={q.id}
          kind="question"
          caseId={caseId}
          item={q}
          locked={asked.locked}
          onSeen={() => goToPage(q.page)}
          onRemove={q.removable ? () => askRemove(q) : undefined}
          twin={questions.find((x) => x.id === q.same_as && x.removable)}
          onRemoveTwin={remove}
          onChange={(next) => {
            setQuestions(questions.map((x, j) => (j === i ? (next as QuestionItem) : x)));
            reload();
          }}
          pack={pack}
          party={party}
          onDraft={() => draft(q.id)}
          extra={(save, busy) => (
            <>
              <Select label={t("setup.questions.kind")} options={kinds} value={q.kind ?? ""} aria-busy={busy || undefined} disabled={asked.locked || busy} onChange={(e) => void save({ kind: e.target.value })} />
              <Checkbox
                label={t("setup.questions.outside")}
                checked={q.outside_expertise}
                aria-busy={busy || undefined}
                disabled={asked.locked || busy}
                onChange={(e) => void save({ outside_expertise: e.target.checked })}
              />
            </>
          )}
        />
      ))}
      {assumptions.length > 0 && <h3>{t("setup.questions.assumptions")}</h3>}
      {assumptions.map((a, i) => (
        <ItemCard
          key={a.id}
          kind="assumption"
          caseId={caseId}
          item={a}
          locked={asked.locked}
          onChange={(next) => {
            setAssumptions(assumptions.map((x, j) => (j === i ? (next as AssumptionItem) : x)));
            reload();
          }}
        />
      ))}
      {note && <NoteView note={note} onClose={() => setNote(null)} />}
      {!asked.locked && !noLetter && (
        <AddQuestion
          open={adding}
          onOpen={() => setAdding(true)}
          onClose={() => setAdding(false)}
          caseId={caseId}
          kinds={kinds}
          onAdded={() => {
            setAdding(false);
            reload();
          }}
        />
      )}
      </div>
      </div>
      {total > 0 && (
        <div className="av-row av-row--spread av-setup-footer">
          {asked.locked ? (
            <>
            <span />
            <LinkButton arrow to={`/cases/${caseId}/${issuesNext ? "issues" : "preparing"}`}>{t("setup.questions.continue")}</LinkButton>
            </>
          ) : (
            <>
              <span className="av-setup-footer__hint">
                {waitingFor(asked) ?? toConfirm(done, total)} · <TextLink to={`/cases/${caseId}/details`} state={{ at: "setup-letter" }}>{t("setup.questions.further")}</TextLink>
              </span>
              <Button arrow disabled={done < total || waitingFor(asked) !== null} onClick={() => confirmAll()}>
                {t("setup.questions.confirm_all")}
              </Button>
            </>
          )}
        </div>
      )}
    </div>
  );
}

/** The server holds a letter back until the person it is about is named (rule 7). */
const NEEDS_NAME = "setup.questions.warning.needs_name";

/** A letter not read yet holds the whole set back, whatever is confirmed so far. */
function waitingFor(asked: Schemas["Questions"]): string | null {
  if (!asked.unread) return null;
  if (asked.reading) return sw("questions.wait_reading");
  if (asked.warnings.includes(NEEDS_NAME)) return sw("questions.warning.needs_name");
  return asked.read_failed ? sw("questions.wait_failed") : sw("questions.wait_blocked");
}

/** What is left before the set can be confirmed, under the button. */
function toConfirm(done: number, total: number): string {
  if (done >= total) return t("setup.questions.ready");
  if (done === 0 && total > 1) return sw("questions.confirm_all_n", { count: total });
  return t("setup.questions.last", { count: total - done });
}

type Change = { text?: string; confirm?: boolean; kind?: string; outside_expertise?: boolean; para_ref?: string };

function ItemCard({
  kind,
  caseId,
  item,
  locked,
  onChange,
  extra,
  pack,
  party,
  onDraft,
  onSeen,
  onRemove,
  twin,
  onRemoveTwin,
}: {
  onSeen?: () => void;
  onRemove?: () => void | Promise<void>;
  twin?: QuestionItem;
  onRemoveTwin?: (target: QuestionItem) => void | Promise<void>;
  pack?: Schemas["CasePack"];
  party?: string;
  onDraft?: () => void | Promise<void>;
  kind: "question" | "assumption";
  caseId: string;
  item: QuestionItem | AssumptionItem;
  locked: boolean;
  onChange: (next: QuestionItem | AssumptionItem) => void;
  extra?: (save: (change: Change) => Promise<void | undefined>, busy: boolean) => ReactNode;
}) {
  const [editing, setEditing] = useState(false);
  const [wording, setWording] = useState(item.confirmed_text ?? item.text_verbatim);
  const [error, setError] = useState<string | null>(null);
  const [paraRef, setParaRef] = useState(item.para_ref ?? "");
  const [saved, setSaved] = useState<string | null>(null);
  const confirmed = item.status === "confirmed" || item.status === "edited";
  // the letter's words, once confirmed as they are, cannot be reworded (state-machines.md); the rest still can change
  const rewordable = (kind === "question" && (item as QuestionItem).source === "expert") || item.status !== "confirmed";
  const headingId = `setup-${kind}-${item.id}`;

  const [pending, setPending] = useState<Change>({});
  const [stale, setStale] = useState<QuestionItem | AssumptionItem | null>(null);
  const wordsOf = (i: QuestionItem | AssumptionItem) => i.confirmed_text ?? i.text_verbatim;
  const saving = useBusy();
  const save = (change: Change, version = item.version) => saving.run(() => send(change, version));
  const send = async (change: Change, version: number) => {
    setError(null);
    try {
      const headers = ifMatch(versionTag(version));
      const next =
        kind === "question"
          ? await unwrap(api.PATCH("/v1/cases/{case_id}/questions/{question_id}", { params: { path: { case_id: caseId, question_id: item.id } }, body: change, headers }))
          : await unwrap(
              api.PATCH("/v1/cases/{case_id}/assumptions/{assumption_id}", {
                params: { path: { case_id: caseId, assumption_id: item.id } },
                body: { text: change.text, confirm: change.confirm },
                headers,
              }),
            );
      onChange(next);
      setSaved(change.text === undefined ? null : sw(next.status === "suggested" ? "questions.saved" : "questions.saved_confirmed"));
      setEditing(false);
      setStale(null);
    } catch (err) {
      if (err instanceof ApiError && err.code === "stale") {
        // Fetch what is saved now, so the expert can choose; their wording stays in the box.
        try {
          const latest = await unwrap(api.GET("/v1/cases/{case_id}/questions", { params: { path: { case_id: caseId } } }));
          const found = [...latest.questions, ...latest.assumptions].find((x) => x.id === item.id);
          if (found) {
            setPending(change);
            setStale(found);
            return;
          }
        } catch {
          /* fall through to the plain message */
        }
      }
      setError(errorMessage(err, { locked: "setup.questions.locked" }));
    }
  };
  // A question the expert added has no letter wording behind it: only the words as they stand now are theirs.
  const own = kind === "question" && (item as QuestionItem).source === "expert";
  const reworded = !own && item.confirmed_text && item.confirmed_text !== item.text_verbatim;
  const outside = kind === "question" && (item as QuestionItem).outside_expertise;

  return (
    <article aria-labelledby={headingId} onFocus={onSeen} onClick={onSeen} className={`av-card av-stack${outside ? " av-setup-card--outside" : ""}`}>
      <div className="av-row av-row--spread">
        <div className="av-row">
          <h4 id={headingId} className="av-visually-hidden">
            {t(`setup.questions.${kind}_number`, { number: item.number })}
          </h4>
          {kind === "question" ? (
            <>
              <span aria-hidden="true">
                <QChip n={item.number} />
              </span>
              <KindPill kind={(item as QuestionItem).kind} pack={pack} />
            </>
          ) : (
            <strong>{t("setup.questions.assumption_label")}</strong>
          )}
        </div>
        {confirmed && (
          <strong className="av-setup-confirmed">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
              <path d="M5 12l5 5 9-10" />
            </svg>
            {t("setup.questions.confirmed")}
          </strong>
        )}
      </div>
      {reworded ? (
        <>
          <p className="av-setup-text">{item.confirmed_text}</p>
          <p className="av-small av-muted">{t("setup.questions.letter_says")}</p>
          <p className="av-setup-quote av-muted">{item.text_verbatim}</p>
        </>
      ) : (
        <p className="av-setup-text">{own ? wordsOf(item) : item.text_verbatim}</p>
      )}
      {own && <p className="av-small av-muted">{t("setup.questions.you_added")}</p>}
      {item.para_ref && <p className="av-mono av-muted av-setup-ref">{t("setup.questions.from_paragraph", { ref: item.para_ref })}</p>}
      {twin && !locked && (
        <Notice tone="warning">
          <p>{sw("questions.same_as", { number: twin.number })}</p>
          <Button variant="secondary" onClick={() => void onRemoveTwin?.(twin)}>
            {sw("questions.keep_letters")}
          </Button>
        </Notice>
      )}
      {outside && <OutsideExpertise question={item as QuestionItem} pack={pack} locked={locked} party={party} onAnswer={() => save({ confirm: true })} onSay={(yes) => save({ outside_expertise: yes })} onDraft={onDraft} />}
      {editing && (
        <form
          className="av-stack"
          onSubmit={(e) => {
            e.preventDefault();
            void save({ text: wording.trim(), ...(own ? { para_ref: paraRef.trim() } : {}) });
          }}
        >
          {rewordable && <TextArea label={sw("questions.box_label")} rows={3} value={wording} onChange={(e) => setWording(e.target.value)} />}
          {own && <TextField name="edit_para_ref" label={t("setup.questions.add_question_para")} placeholder="4(a)" value={paraRef} onChange={(e) => setParaRef(e.target.value)} />}
          {extra?.(save, saving.busy)}
          <div className="av-row">
            {rewordable && (
              <Button type="submit" variant="secondary" busy={saving.busy} disabled={!wording.trim()}>
                {t("setup.questions.save_wording")}
              </Button>
            )}
            <Button variant="quiet" onClick={() => setEditing(false)}>
              {rewordable ? t("setup.cancel") : sw("questions.done")}
            </Button>
          </div>
        </form>
      )}
      {error && (
        <Notice tone="error">
          <p>{error}</p>
        </Notice>
      )}
      {saved && !editing && (
        <Notice tone="success">
          <p>{saved}</p>
        </Notice>
      )}
      {!locked && !editing && (
        <div className="av-row">
          {!confirmed && <Button variant="secondary" onClick={() => save({ confirm: true })}>{t("setup.questions.confirm")}</Button>}
          {(rewordable || extra) && (
            <Button variant="quiet" onClick={() => setEditing(true)}>
              {rewordable ? t("setup.questions.change_wording") : sw("questions.change_kind")}
            </Button>
          )}
          {onRemove && (
            <Button variant="quiet" onClick={() => void onRemove()}>
              {sw("questions.delete")}
            </Button>
          )}
        </div>
      )}
      {stale && (
        <StaleChoice
          draft={pending.text ?? (pending.confirm ? t("setup.questions.confirm") : pending.kind ? humanise(pending.kind) : wordsOf(item))}
          saved={wordsOf(stale)}
          savedVersion={stale.version}
          onKeepMine={(version) => save(pending, version)}
          onUseSaved={() => {
            onChange(stale);
            setEditing(false);
            setStale(null);
          }}
          onClose={() => setStale(null)}
        />
      )}
    </article>
  );
}

/** The kind of question as a quiet pill, in the pack's word. */
function KindPill({ kind, pack }: { kind: string | null | undefined; pack?: Schemas["CasePack"] }) {
  const type = pack?.question_types.find((q) => q.key === kind);
  if (!kind) return null;
  return (
    <span className="av-setup-kind" data-testid="kind-pill">
      {t(String(type?.label_key ?? ""), {}, humanise(kind))}
    </span>
  );
}

/** Why a question may be outside the expert's field, and the parts the pack says the expert still answers. */
function OutsideExpertise({
  question,
  pack,
  locked,
  party,
  onAnswer,
  onSay,
  onDraft,
}: {
  onSay: (yes: boolean) => void | Promise<unknown>;
  question: QuestionItem;
  pack?: Schemas["CasePack"];
  locked: boolean;
  party?: string | undefined;
  onAnswer: () => void | Promise<unknown>;
  onDraft?: (() => void | Promise<void>) | undefined;
}) {
  const type = (pack?.question_types as { key: string; parts?: { key: string; label_key?: string }[] }[] | undefined)?.find((q) => q.key === question.kind);
  const parts = (question.answer_parts ?? [])
    .map((key) => {
      const part = type?.parts?.find((p) => p.key === key);
      return t(String(part?.label_key ?? ""), {}, humanise(key)).toLowerCase();
    })
    .join(` ${t("setup.questions.and")} `);
  return (
    <>
      <div className="av-setup-expertise">
        <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" aria-hidden="true" focusable="false">
          <circle cx="12" cy="12" r="9" />
          <path d="M12 7v6M12 16.5v.5" />
        </svg>
        <p>
          <strong>{question.outside_expertise_source === "expert" ? t("setup.questions.expertise_expert") : t("setup.questions.expertise_pack")}</strong>
          {parts && <> {t("setup.questions.expertise_parts", { parts })}</>}
        </p>
      </div>
      {!locked && question.outside_expertise_source === "pack" && question.status === "suggested" && (
        <div className="av-row">
          <p>{sw("questions.expertise_ask", { profession: pack?.profession ?? "" })}</p>
          <Button variant="secondary" onClick={() => void onSay(true)}>
            {sw("questions.yes")}
          </Button>
          <Button variant="secondary" onClick={() => void onSay(false)}>
            {sw("questions.no")}
          </Button>
        </div>
      )}
      {parts && question.outside_expertise && question.status === "confirmed" && <p className="av-setup-answer">{sw("questions.parts_only", { parts })}</p>}
      {!locked && (
        <div className="av-row">
          {parts && question.status === "suggested" && (
            <Button variant="secondary" onClick={onAnswer}>
              {t("setup.questions.answer_only", { parts })}
            </Button>
          )}
          {onDraft && (
            <Button variant="secondary" onClick={onDraft}>
              {party ? t("setup.questions.draft_note_to", { party }) : t("setup.questions.draft_note")}
            </Button>
          )}
        </div>
      )}
    </>
  );
}

/** The expert's own question, for one the reading missed: it still has to be confirmed like the rest. */
function AddQuestion({ open, onOpen, onClose, caseId, kinds, onAdded }: { open: boolean; onOpen: () => void; onClose: () => void; caseId: string; kinds: Option[]; onAdded: () => void }) {
  const [text, setText] = useState("");
  const [para, setPara] = useState("");
  const [kind, setKind] = useState(kinds[0]?.value ?? "");
  const [error, setError] = useState<string | null>(null);
  const saving = useBusy();
  if (!open) {
    return (
      <div>
        <Button variant="secondary" onClick={onOpen}>
          {t("setup.questions.add_question")}
        </Button>
      </div>
    );
  }
  const submit = () =>
    saving.run(async () => {
      setError(null);
      try {
        await unwrap(api.POST("/v1/cases/{case_id}/questions", { params: { path: { case_id: caseId } }, body: { text: text.trim(), para_ref: para.trim() || null, kind } }));
        setText("");
        setPara("");
        onAdded();
      } catch (err) {
        setError(errorMessage(err));
      }
    });
  return (
    <form
      className="av-card av-stack"
      aria-label={t("setup.questions.add_question")}
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
    >
      <TextArea label={t("setup.questions.add_question_text")} rows={3} value={text} onChange={(e) => setText(e.target.value)} />
      <TextField name="para_ref" label={t("setup.questions.add_question_para")} placeholder="4(a)" value={para} onChange={(e) => setPara(e.target.value)} />
      <Select label={t("setup.questions.kind")} options={kinds} value={kind} onChange={(e) => setKind(e.target.value)} />
      {error && (
        <Notice tone="error">
          <p>{error}</p>
        </Notice>
      )}
      <div className="av-row">
        <Button type="submit" busy={saving.busy} disabled={!text.trim()}>
          {t("setup.questions.add_question_submit")}
        </Button>
        <Button variant="quiet" onClick={onClose}>
          {t("setup.cancel")}
        </Button>
      </div>
    </form>
  );
}

/** The letter itself, page by page as pictures, so the expert reads it while checking the questions. */
function LetterPane({ caseId, versionId }: { caseId: string; versionId: string | null }) {
  const [urls, setUrls] = useState<(string | null)[]>([]);
  const made = useRef<string[]>([]);
  useEffect(() => {
    if (!versionId) return;
    let cancelled = false;
    const load = async () => {
      try {
        const { page_count } = await unwrap(api.GET("/v1/cases/{case_id}/instructions/{version_id}/pages", { params: { path: { case_id: caseId, version_id: versionId } } }));
        setUrls(Array.from({ length: page_count }, () => null));
        for (let n = 1; n <= page_count; n++) {
          const blob = await unwrap(api.GET("/v1/cases/{case_id}/instructions/{version_id}/pages/{page_number}", { params: { path: { case_id: caseId, version_id: versionId, page_number: n } }, parseAs: "blob" }));
          if (cancelled) return;
          const url = URL.createObjectURL(blob as Blob);
          made.current.push(url);
          setUrls((now) => now.map((u, i) => (i === n - 1 ? url : u)));
        }
      } catch {
        /* the questions still work without the pictures */
      }
    };
    void load();
    return () => {
      cancelled = true;
      made.current.forEach((u) => URL.revokeObjectURL(u));
      made.current = [];
    };
  }, [caseId, versionId]);
  if (urls.length === 0) return null;
  return (
    <section aria-label={t("setup.questions.letter_title")} data-letter-pane className="av-setup-letter av-stack">
      <span className="av-mono av-setup-letter__head">{t("setup.questions.letter_title")}</span>
      <PageViewer
        pages={urls.map((src, i) => ({
          src,
          id: `letter-page-${i + 1}`,
          label: t("setup.questions.letter_page", { page: i + 1 }),
          children: <span className="av-setup-letter__caption">{t("setup.questions.letter_page", { page: i + 1 })}</span>,
        }))}
      />
    </section>
  );
}
