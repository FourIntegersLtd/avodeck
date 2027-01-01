// S18 Sign and send (docs/design/screens/S18-SignSend.dc.html), shown on the final check's screen: the document and
// the saved signature, the declaration wording from the pack, one confirm box, signing (behind the code), who it goes
// to, then marking it as sent (also behind the code); a served report is shown locked and read-only with where it went.
import { useState } from "react";
import { useCaseFrame } from "../../foundation/lib/caseFrame";
import { errorAction, errorMessage, type ErrorAction } from "../../foundation/lib/errors";
import { useAskingForCode, useStepUp } from "../../foundation/lib/stepUp";
import { useResource } from "../../foundation/lib/useResource";
import { api, apiOrigin, ApiError, unwrap, type Schemas } from "../../foundation/platform-client";
import { Button, Checkbox, Dialog, LinkButton, Notice, TextField } from "../../foundation/ui";
import { reportFile, longDate, useLocale } from "./shared";
import { todayIso } from "../../foundation/i18n/dates";
import { DownloadLink } from "./download";
import { w } from "./words";

type Version = Schemas["VersionOut"];
const VIAS = ["email", "post", "portal", "hand", "other"] as const;
const SIGN_ERRORS = ["final_check_needed", "final_check_failed", "citation_problems", "declaration_not_acknowledged", "signature_unavailable", "not_built", "already_served", "not_locked", "hash_mismatch", "recipient_email_invalid", "processing_changed", "not_signable"] as const;
const BACK_TO_CHECK = ["processing_changed", "not_signable"]; // the pages moved on: the check says what now
const CHECK_AGAIN = ["final_check_needed", "final_check_failed"]; // put right by checking the report again
const ERRORS: Record<string, string> = Object.fromEntries(SIGN_ERRORS.map((code) => [code, `report.sign.error.${code}`]));

function Paper() {
  return (
    <svg className="rp-thumb" width="96" height="128" viewBox="0 0 96 128" aria-hidden="true" focusable="false">
      <rect x="0.5" y="0.5" width="95" height="127" rx="2" className="rp-thumb__page" />
      <rect x="10" y="14" width="34" height="5" className="rp-thumb__title" />
      <path d="M10 27h76M10 35h76M10 43h60M10 51h76M10 59h40" className="rp-thumb__lines" />
    </svg>
  );
}

const useMe = () => useResource(() => unwrap(api.GET("/v1/me/profile")), [], { cache: "report/SignSend#SignPanel:me" });

/** The same test as the server's (routes_sign): the server still decides. */
const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s.]+$/;

/** Who the report goes to: the newest of the case's current instructing parties (slice C's record). */
function useRecipient(caseId: string) {
  const parties = useResource(() => unwrap(api.GET("/v1/cases/{case_id}/instructing-parties", { params: { path: { case_id: caseId } } })), [caseId]);
  const to = parties.data?.current[parties.data.current.length - 1] ?? null;
  return { to, bad: !!to && !EMAIL.test(to.email ?? "") };
}

function BadAddress({ caseId, name, email }: { caseId: string; name: string; email: string | null | undefined }) {
  return (
    <>
      <p>{w(email ? "sign.missing.address" : "sign.missing.no_address", { name })}</p>
      <LinkButton variant="secondary" to={`/cases/${caseId}/details`}>{w("sign.address_fix")}</LinkButton>
    </>
  );
}

export type Unmet = { key: string; text: string; to: string | null; link: string };

/** The sign address before the report can be signed: every missing thing with its own link, and Sign off. */
export function SignBlocked({ caseId, unmet, stillOpen = false }: { caseId: string; unmet: Unmet[]; stillOpen?: boolean }) {
  const me = useMe();
  const profile = me.data;
  const noDetails = !!profile && !(profile.full_name && profile.registration_body && profile.registration_number);
  const noSignature = !!profile?.missing_steps?.includes("signature");
  // blocked, yet nothing left to list: what failed has been put right since the check ran
  const nothing = !!profile && !noDetails && !noSignature && unmet.length === 0;
  // what is still open is listed above, so with nothing else missing there is nothing to add
  if (stillOpen && unmet.length === 0 && !noDetails && !noSignature) return null;
  return (
    <section ref={(el) => el?.scrollIntoView?.()} className="rp-card av-stack" aria-labelledby="blocked-title">
      <h2 id="blocked-title" className="rp-card__title">{w("sign.title")}</h2>
      <p id="blocked-why">{w("sign.missing_intro")}</p>
      <ul className="av-report-list" aria-labelledby="blocked-why">
        {noDetails && (
          <li className="av-report-item">
            <p>{w("sign.missing.profile")}</p>
            <LinkButton variant="secondary" to="/profile">{w("sign.missing.profile_link")}</LinkButton>
          </li>
        )}
        {noSignature && (
          <li className="av-report-item">
            <p>{w("sign.signature_none")}</p>
            <LinkButton variant="secondary" to="/profile">{w("sign.signature_add")}</LinkButton>
          </li>
        )}
        {unmet.map((u) => (
          <li key={u.key} className="av-report-item">
            <p>{u.text}</p>
            {u.to && <LinkButton variant="secondary" to={u.to}>{u.link}</LinkButton>}
          </li>
        ))}
        {nothing && (
          <li className="av-report-item">
            <p>{w("sign.missing.check")}</p>
            <LinkButton variant="secondary" to={`/cases/${caseId}/report`}>{w("sign.missing.report_link")}</LinkButton>
          </li>
        )}
      </ul>
      <div className="av-row">
        <Button variant="secondary" disabled aria-describedby="blocked-why">{w("sign.submit_plain")}</Button>
      </div>
    </section>
  );
}

function Document({ version, ready }: { version: Version; ready: boolean }) {
  const locale = useLocale();
  const { pack } = useCaseFrame();
  const status = version.status;
  const appendices = (pack.report_appendices ?? []).length;
  return (
    <section className="rp-card rp-doc" aria-labelledby="doc-title">
      <Paper />
      <div>
        <h3 id="doc-title" className="rp-doc__title">{version.title ?? version.display_name}</h3>
        <p className="av-muted">
          {version.page_count ? <span>{appendices > 0 ? w("sign.pages_appendices", { pages: version.page_count, count: appendices }) : w("sign.pages", { pages: version.page_count })}</span> : null}{" "}
          {status === "draft" && !ready && <span className="av-badge">{w("sign.not_ready")}</span>}
          {status === "locked" && <span className="av-badge">{w("sign.locked")}</span>}
          {status === "served" && <span className="av-badge av-badge--on">{w("sign.served")}</span>}
          {status === "withdrawn" && <span className="av-badge">{w("sign.withdrawn")}</span>}
        </p>
        <p className="av-muted">{w("sign.version_dated", { date: longDate(version.created_at, locale) })}</p>
      </div>
    </section>
  );
}

function Downloads({ caseId, versionId }: { caseId: string; versionId: string }) {
  return (
    <div className="av-row">
      <DownloadLink className="av-button av-button--secondary" {...reportFile(caseId, versionId, "docx")}>{w("sign.download_word")}</DownloadLink>
      <DownloadLink className="av-button av-button--secondary" {...reportFile(caseId, versionId, "pdf")}>{w("sign.download_pdf")}</DownloadLink>
    </div>
  );
}

/** A report that has been signed: mark it as sent, see where it went, withdraw it, or move on to the invoice. */
export function AfterSigning({ caseId, version, onChanged }: { caseId: string; version: Version; onChanged: () => void }) {
  const status = version.status;
  return (
    <div className="av-page rp-page rp-page--narrow">
      <h1 className="rp-title">{w("sign.title")}</h1>
      <div className="rp-pair"><Document version={version} ready /></div>
      {status === "locked" && (
        <>
          <Downloads caseId={caseId} versionId={version.id} />
          <Serve caseId={caseId} versionId={version.id} onDone={onChanged} />
        </>
      )}
      {(status === "served" || status === "withdrawn") && (
        <>
          <Notice tone="mint"><p>{w("sign.served_note")}</p></Notice>
          <Downloads caseId={caseId} versionId={version.id} />
          <Servings caseId={caseId} versionId={version.id} />
          <div className="rp-bar">
            {status === "served" ? <Withdraw caseId={caseId} versionId={version.id} onDone={onChanged} /> : <span />}
            <LinkButton arrow to={`/cases/${caseId}/invoice`}>{w("sign.invoice")}</LinkButton>
          </div>
        </>
      )}
    </div>
  );
}

/** "Name, profession · body number", leaving out whatever the profile does not have. */
function signatureLine(p: Schemas["Profile"]): string {
  const registration = [p.registration_body, p.registration_number].filter(Boolean).join(" ");
  const named = [p.full_name, p.profession].filter(Boolean).join(", ");
  return [named, registration].filter(Boolean).join(" · ");
}

/** The sign section of a report whose check passed. */
export function SignPanel({ caseId, version, declarations, onDone, onCheckAgain, onRefused, signing }: { signing?: boolean; onRefused: (message: string) => void; caseId: string; version: Version; declarations: Schemas["CasePack"]["declarations"]; onDone: () => void; onCheckAgain: () => void }) {
  const stepUp = useStepUp();
  const { item, pack } = useCaseFrame();
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const asking = useAskingForCode();
  const [error, setError] = useState<{ message: string; code: string; action: ErrorAction | null } | null>(null);
  const [read, setRead] = useState(false);
  const [signed, setSigned] = useState(false);
  const [picture, setPicture] = useState<"loading" | "shown" | "none">("loading");
  const me = useMe();
  const vocabulary = pack.vocabulary as Record<string, unknown>;
  const declarationName = typeof vocabulary.declaration_name === "string" ? vocabulary.declaration_name : null;
  const partyName = (key: string | null | undefined) => (pack.instructing_party_types as Array<{ key: string; label?: string }>).find((p) => p.key === key)?.label ?? null;
  const { to, bad } = useRecipient(caseId);
  const party = partyName(to?.type_key ?? item.instructing_party_type);

  const sign = async () => {
    setError(null);
    setBusy(true);
    try {
      const out = await stepUp(() => unwrap(api.POST("/v1/cases/{case_id}/report/sign", { params: { path: { case_id: caseId } }, body: { declaration_confirmed: true } })));
      if (out) {
        setSigned(true);
        onDone();
      }
    } catch (err) {
      const code = err instanceof ApiError ? err.code : "";
      if (BACK_TO_CHECK.includes(code)) onRefused(errorMessage(err, ERRORS));
      else setError({ message: errorMessage(err, ERRORS), code, action: errorAction(err, caseId) });
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <h2 ref={(el) => signing && el?.scrollIntoView?.()} className="rp-title">{w("sign.title")}</h2>
      <div className="rp-pair">
        <Document version={version} ready />
        <section className="rp-card rp-signature" aria-labelledby="sig-title">
          <h3 id="sig-title" className="rp-card__title">{w("sign.signature")}</h3>
          {picture !== "none" && (
            <img className="rp-signature__image" src={`${apiOrigin()}/v1/me/signature/image`} alt={w("sign.signature_alt")} onLoad={() => setPicture("shown")} onError={() => setPicture("none")} />
          )}
          {picture === "shown" && <p className="av-muted">{w("sign.signature_body")}</p>}
          {picture === "none" && (
            <>
              <p>{w("sign.signature_none")}</p>
              <LinkButton variant="secondary" to="/profile">{w("sign.signature_add")}</LinkButton>
            </>
          )}
          {me.data?.full_name && <p className="rp-signature__line">{signatureLine(me.data)}</p>}
        </section>
      </div>
      <section className="rp-card" aria-labelledby="decl-title">
        <h2 id="decl-title" className="rp-card__title">{declarationName ? declarationName.charAt(0).toUpperCase() + declarationName.slice(1) : w("sign.declaration")}</h2>
        <div className="rp-declaration">
          {declarations.map((d) =>
            (d.text ?? "").split("\n\n").map((part) => (
              <p key={`${d.key}-${part}`} className="av-report-declaration">{part}</p>
            )),
          )}
        </div>
        <Checkbox label={declarationName ? w("sign.confirm", { declaration: declarationName.toLowerCase() }) : w("sign.confirm_plain")} checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />
      </section>
      {to && party && <p className="rp-note">{to.email ? w("sign.to", { name: to.name, email: to.email, party }) : w("sign.to_no_email", { name: to.name, party })}</p>}
      {bad && to && <Notice tone="amber"><BadAddress caseId={caseId} name={to.name} email={to.email} /><p>{w("sign.address_blocks_email")}</p></Notice>}
      <p className="rp-note">{party ? w("sign.note", { party }) : w("sign.note_plain")}</p>
      {error && (
        <Notice tone="error">
          <p>{error.message}</p>
          {error.action && <LinkButton to={error.action.to}>{error.action.label}</LinkButton>}
          {CHECK_AGAIN.includes(error.code) && <Button variant="secondary" onClick={() => { setError(null); onCheckAgain(); }}>{w("sign.check_again")}</Button>}
          {error.code === "declaration_not_acknowledged" && <Acknowledge caseId={caseId} onDone={() => { setRead(true); setError(null); }} />}
        </Notice>
      )}
      {read && <Notice tone="mint"><p>{w("sign.acknowledged")}</p></Notice>}
      {signed && <Notice tone="mint"><p>{w("sign.signed")}</p></Notice>}
      <div className="rp-bar">
        <Downloads caseId={caseId} versionId={version.id} />
        <div className="rp-bar__actions">
          {!confirmed && <span className="av-muted" id="sign-why">{w("sign.tick_first")}</span>}
          <Button arrow disabled={!confirmed || busy} aria-describedby={confirmed ? undefined : "sign-why"} onClick={() => sign()}>{busy && !asking ? w("sign.signing") : party ? w("sign.submit", { party }) : w("sign.submit_plain")}</Button>
        </div>
      </div>
    </>
  );
}

/** Changed declaration wording blocks signing until it is acknowledged. On the final check the wording is shown
 * with the button (the sign section is not there yet); in the sign section it is already on the page. */
export function Acknowledge({ caseId, declarations, onDone }: { caseId: string; declarations?: Schemas["CasePack"]["declarations"]; onDone?: () => void }) {
  const [done, setDone] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const acknowledge = async () => {
    setError(null);
    try {
      await unwrap(api.POST("/v1/cases/{case_id}/report/declarations/acknowledge", { params: { path: { case_id: caseId } } }));
      setDone(true);
      onDone?.();
    } catch (err) {
      setError(errorMessage(err, ERRORS));
    }
  };
  if (done) return <p>{w("sign.acknowledged_check")}</p>;
  return (
    <div className="av-stack">
      {declarations?.map((d) => (d.text ?? "").split("\n\n").map((part) => <p key={`${d.key}-${part}`} className="av-report-declaration">{part}</p>))}
      {error && <Notice tone="error"><p>{error}</p></Notice>}
      <div className="av-row"><Button variant="secondary" onClick={() => acknowledge()}>{w("sign.acknowledge")}</Button></div>
    </div>
  );
}

function Serve({ caseId, versionId, onDone }: { caseId: string; versionId: string; onDone: () => void }) {
  const stepUp = useStepUp();
  const [servedOn, setServedOn] = useState(todayIso());
  const [via, setVia] = useState<(typeof VIAS)[number]>("email");
  const [error, setError] = useState<string | null>(null);
  const serve = async () => {
    setError(null);
    try {
      const out = await stepUp(() =>
        unwrap(api.POST("/v1/cases/{case_id}/report/versions/{version_id}/serve", { params: { path: { case_id: caseId, version_id: versionId } }, body: { served_on: servedOn, sent_via: via, recipient_party_id: null } })),
      );
      if (out) onDone();
    } catch (err) {
      setError(errorMessage(err, ERRORS));
    }
  };
  return (
    <section className="rp-card av-stack" aria-labelledby="serve-title">
      <h3 id="serve-title">{w("sign.serve")}</h3>
      <Notice tone="mint"><p>{w("sign.signed")}</p></Notice>
      <p>{w("sign.serve_intro")}</p>
      {error && <Notice tone="error"><p>{error}</p></Notice>}
      <TextField label={w("sign.served_on")} name="served_on" type="date" value={servedOn} onChange={(e) => setServedOn(e.target.value)} />
      <div className="av-field">
        <label className="av-field__label" htmlFor="sent-via">{w("sign.sent_via")}</label>
        <select id="sent-via" className="av-input" value={via} onChange={(e) => setVia(e.target.value as (typeof VIAS)[number])}>
          {VIAS.map((v) => (
            <option key={v} value={v}>{w(`sign.via.${v}`)}</option>
          ))}
        </select>
      </div>
      <div className="rp-bar">
        <span />
        <Button arrow onClick={() => serve()} disabled={!servedOn}>{w("sign.serve")}</Button>
      </div>
    </section>
  );
}

function Servings({ caseId, versionId }: { caseId: string; versionId: string }) {
  const locale = useLocale();
  const found = useResource(() => unwrap(api.GET("/v1/cases/{case_id}/report/versions/{version_id}/servings", { params: { path: { case_id: caseId, version_id: versionId } } })), [caseId, versionId], { cache: "report/SignSend#Servings:found" });
  if (!found.data || found.data.servings.length === 0) return null;
  return (
    <section className="rp-card av-stack" aria-labelledby="servings-title">
      <h3 id="servings-title">{w("sign.servings")}</h3>
      <ul className="av-report-list">
        {found.data.servings.map((s) => (
          <li key={s.id} className="av-report-item">
            {w("sign.serving", { date: longDate(s.served_on, locale), via: (VIAS as readonly string[]).includes(s.sent_via) ? w(`sign.via.${s.sent_via as (typeof VIAS)[number]}`) : s.sent_via })}
          </li>
        ))}
      </ul>
    </section>
  );
}

function Withdraw({ caseId, versionId, onDone }: { caseId: string; versionId: string; onDone: () => void }) {
  const stepUp = useStepUp();
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const confirm = async () => {
    if (!reason.trim()) return setProblem(w("sign.reason_needed"));
    setProblem(null);
    try {
      const out = await stepUp(() =>
        unwrap(api.POST("/v1/cases/{case_id}/report/versions/{version_id}/withdraw", { params: { path: { case_id: caseId, version_id: versionId } }, body: { reason: reason.trim() } })),
      );
      if (out) {
        setOpen(false);
        onDone();
      }
    } catch (err) {
      setProblem(errorMessage(err, ERRORS));
    }
  };
  return (
    <>
      <Button variant="danger" onClick={() => setOpen(true)}>{w("sign.withdraw")}</Button>
      {open && (
        <Dialog title={w("sign.withdraw_title")} onClose={() => setOpen(false)}>
          <div className="av-stack">
            <TextField label={w("sign.withdraw_reason")} name="reason" value={reason} onChange={(e) => setReason(e.target.value)} error={problem ?? undefined} />
            <div className="av-row">
              <Button variant="danger" onClick={() => confirm()}>{w("sign.withdraw_confirm")}</Button>
              <Button variant="secondary" onClick={() => setOpen(false)}>{w("sign.cancel")}</Button>
            </div>
          </div>
        </Dialog>
      )}
    </>
  );
}
