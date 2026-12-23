// Screen 08b, ask the instructing party for what's missing. The API drafts the email from the pack's
// wording (patient details left out); the expert may edit it, the API notes the request in the case
// record, and the expert's own email opens with it.
import { useEffect, useRef, useState } from "react";
import { useConfirm } from "../../foundation/lib/confirm";
import { useSession } from "../../foundation/lib/session";
import { useCaseFrame } from "../../foundation/lib/caseFrame";
import { errorMessage } from "../../foundation/lib/errors";
import { useResource } from "../../foundation/lib/useResource";
import {
  api,
  ApiError,
  idempotencyKey,
  unwrap,
  type Schemas,
} from "../../foundation/platform-client";
import {
  BackLink,
  Button,
  Checkbox,
  LoadError,
  Loading,
  Menu,
  MenuItem,
  MenuSection,
  Notice,
  SectionIcon,
  TextLink,
  useBusy,
} from "../../foundation/ui";
import { formatDay } from "../../foundation/i18n/dates";
import { casePath } from "./data";
import { formatNumber } from "./format";
import { TickIcon } from "./icons";
import { mail } from "../../foundation/lib/mail";
import { w, wn } from "./words";

// What goes in the email, and whether the more-time line is in it.
type Content = Schemas["RequestSent"] & { extension?: boolean };

const OWN = { not_found: "pipeline.ask.err.not_found", conflict: "pipeline.ask.err.conflict" };

export function AskInstructingParty() {
  const { item, pack } = useCaseFrame();
  const { me } = useSession();
  const caseId = item.id;
  const found = useResource(async () => {
    const path = casePath(caseId);
    const [draft, summary] = await Promise.all([
      unwrap(
        api.POST("/v1/cases/{case_id}/instructing-party-requests/draft", {
          ...path,
          body: { extension: false },
        }),
      ),
      unwrap(api.GET("/v1/cases/{case_id}/bundle/summary", path)),
    ]);
    return { draft, summary };
  }, [caseId]);
  const [to, setTo] = useState("");
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const redraft = useBusy();
  const confirm = useConfirm();
  const written = useRef(""); // the message as the API last wrote it; anything else is the expert's
  const [more, setMore] = useState(false);
  const [opened, setOpened] = useState<Content | null>(null);
  const [notice, setNotice] = useState<{
    tone: "success" | "error";
    text: string;
  } | null>(null);

  useEffect(() => {
    if (!found.data) return;
    // An email opened before and never confirmed comes back as the expert had it.
    const drafted: Schemas["RequestDraft"] & { opened?: Content | null } = found.data.draft;
    const kept = drafted.opened;
    setTo(kept?.to ?? "");
    setSubject(kept?.subject ?? drafted.subject);
    setBody(kept?.body ?? drafted.body);
    written.current = drafted.body;
    setMore(Boolean(kept?.extension));
    setOpened(kept ?? null);
    setNotice(kept ? { tone: "success", text: w("ask.opened_before") } : null);
  }, [found.data]);

  if (found.error)
    return (
      <div className="av-page">
        <LoadError onRetry={found.reload} />
      </div>
    );
  if (!found.data)
    return (
      <div className="av-page">
        <Loading />
      </div>
    );
  const { draft, summary } = found.data;
  const last = Math.max(
    summary.pages,
    ...summary.versions.map((v) => v.last_page_no ?? 0),
  );
  const setAside = (summary.quarantine_confirmed ?? []).map((q) => q.page_id);

  // Opening the email records only that a draft was opened; the expert then says if it was sent.
  async function record(content: Content, sent: boolean) {
    setBusy(true);
    setNotice(null);
    try {
      const logged = await unwrap(
        api.POST("/v1/cases/{case_id}/instructing-party-requests", {
          ...casePath(caseId),
          headers: idempotencyKey(),
          body: { ...content, sent },
        }),
      );
      if (sent) {
        setOpened(null);
        setNotice({ tone: "success", text: w("ask.sent") });
      } else {
        mail.open(logged.mailto);
        setOpened(content);
        setNotice({ tone: "success", text: w("ask.opened") });
      }
    } catch (error) {
      const text =
        error instanceof ApiError && error.status === 422
          ? w("ask.check")
          : errorMessage(error, OWN);
      setNotice({ tone: "error", text });
    } finally {
      setBusy(false);
    }
  }

  function send() {
    const address = to.trim();
    void record(
      {
        ...(address ? { to: address } : {}),
        subject,
        body,
        missing_item_ids: draft.missing_item_ids,
        clearer_copy_page_ids: draft.clearer_copy_page_ids,
        quarantined_page_ids: setAside,
        ...(more ? { extension: true } : {}),
      } as Content,
      false,
    );
  }

  async function askMore(on: boolean) {
    setNotice(null);
    if (
      body !== written.current &&
      !(await confirm({
        message: w("ask.rewrite"),
        confirmLabel: w("ask.rewrite_yes"),
        cancelLabel: w("ask.rewrite_no"),
      }))
    )
      return;
    try {
      const again = await unwrap(
        api.POST("/v1/cases/{case_id}/instructing-party-requests/draft", {
          ...casePath(caseId),
          body: { extension: on },
        }),
      );
      setBody(again.body);
      written.current = again.body;
      setMore(on);
    } catch (error) {
      setNotice({ tone: "error", text: errorMessage(error, OWN) });
    }
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(`${subject}\n\n${body}`);
      setNotice({ tone: "success", text: w("ask.copied") });
    } catch (error) {
      setNotice({ tone: "error", text: errorMessage(error, OWN) });
    }
  }

  const noticeBox = notice && (
        <Notice tone={notice.tone}>
          <p>{notice.text}</p>
          {opened && (
            <Button variant="secondary" disabled={busy} onClick={() => void record(opened, true)}>
              {w("ask.confirm_sent")}
            </Button>
          )}
          {notice.tone === "error" && <TextLink to={`/cases/${caseId}/bundle`}>{w("back")}</TextLink>}
        </Notice>
      );

  if (draft.nothing_to_ask)
    return (
      <div className="av-page pl-ask-page">
        <header className="pl-ask-head">
          <BackLink to={`/cases/${caseId}/bundle`}>{w("back")}</BackLink>
          <h1>{w("ask.title", { label: draft.label })}</h1>
          <p className="pl-lead">{w("ask.nothing")}</p>
        </header>
        {noticeBox}
      </div>
    );

  return (
    <div className="av-page pl-ask-page">
      <header className="pl-ask-head">
        <BackLink to={`/cases/${caseId}/bundle`}>{w("back")}</BackLink>
        <h1>{w("ask.title", { label: draft.label })}</h1>
        <p className="pl-lead">{w("ask.intro")}</p>
      </header>
      <div className="pl-ask">
        <section className="pl-letter" aria-label={w("ask.body")}>
          <dl className="pl-letter__head">
            <dt>
              <label htmlFor="pl-ask-to">{w("ask.to")}</label>
            </dt>
            <dd>
              <input id="pl-ask-to" name="to" className="av-input" type="email" autoComplete="email" aria-describedby="pl-ask-to-hint" value={to} onChange={(e) => setTo(e.target.value)} />
              <span id="pl-ask-to-hint" className="pl-note">{w("ask.to_hint")}</span>
            </dd>
            {me.person.full_name && (
              <>
                <dt>{w("ask.from")}</dt>
                <dd>{w("ask.from_usual", { name: me.person.full_name })}</dd>
              </>
            )}
            {editing ? (
              <>
                <dt>
                  <label htmlFor="pl-ask-subject">{w("ask.subject")}</label>
                </dt>
                <dd>
                  <input id="pl-ask-subject" name="subject" className="av-input" value={subject} onChange={(e) => setSubject(e.target.value)} />
                </dd>
              </>
            ) : (
              <>
                <dt>{w("ask.subject")}</dt>
                <dd className="pl-strong">{subject}</dd>
              </>
            )}
          </dl>
          {editing ? (
            <div className="pl-letter__edit">
              <label className="av-visually-hidden" htmlFor="pl-ask-body">
                {w("ask.body")}
              </label>
              <textarea id="pl-ask-body" className="av-textarea" rows={14} value={body} onChange={(e) => setBody(e.target.value)} />
            </div>
          ) : (
            <p className="pl-letter__body">{body}</p>
          )}
          <div className="pl-letter__foot">
            <span className="pl-note">{w("ask.private")}</span>
            {editing ? (
              <Button variant="quiet" onClick={() => setEditing(false)}>
                {w("ask.done_editing")}
              </Button>
            ) : (
              <Button variant="quiet" onClick={() => setEditing(true)}>
                {w("ask.edit")}
              </Button>
            )}
          </div>
        </section>
        <aside className="pl-aside">
          {draft.unreadable_document_names.length > 0 && (
            <section className="av-card pl-next">
              <h2>{w("ask.files")}</h2>
              <ul className="pl-steps-plain">
                {draft.unreadable_document_names.map((name, i) => (
                  <li key={draft.unreadable_document_ids[i] ?? name}>{name}</li>
                ))}
              </ul>
              <p>{w("ask.files_note")}</p>
            </section>
          )}
          <section className="av-card pl-next">
            <SectionIcon glyph="send" />
            <h2>{w("ask.next")}</h2>
            <ul className="pl-ticks">
              {(["ask.next_noted", "ask.next_arrive", "ask.next_keep"] as const).map((key) => (
                <li key={key}>
                  <TickIcon />
                  <span>{key === "ask.next_arrive" ? w(key, { last: formatNumber(last, pack.locale) }) : w(key)}</span>
                </li>
              ))}
            </ul>
          </section>
          {draft.extension && (
            <section className="pl-more av-notice av-notice--amber">
              <h2>{w("ask.more_time")}</h2>
              <p>
                {w("ask.more_time_due", {
                  due: formatDay(draft.extension.due_date, pack.locale),
                })}
              </p>
              <Checkbox
                label={wn(
                  "ask.more_time_add",
                  draft.extension.days,
                  pack.locale,
                  {
                    after: formatDay(draft.extension.after_date, pack.locale),
                  },
                )}
                checked={more}
                disabled={editing || redraft.busy}
                aria-busy={redraft.busy ? "true" : undefined}
                onChange={(e) => void redraft.run(() => askMore(e.target.checked))}
              />
              {editing && <p className="pl-note">{w("ask.more_time_editing")}</p>}
              {redraft.busy && <p role="status">{w("ask.updating")}</p>}
            </section>
          )}
        </aside>
      </div>
      {noticeBox}
      <div className="pl-actions">
        <Menu label={w("ask.more")} trigger={w("ask.more")}>
          <MenuSection>
            <MenuItem onClick={copy}>{w("ask.copy")}</MenuItem>
          </MenuSection>
        </Menu>
        <Button arrow onClick={send} disabled={busy}>
          {w("ask.send")}
        </Button>
      </div>
    </div>
  );
}
