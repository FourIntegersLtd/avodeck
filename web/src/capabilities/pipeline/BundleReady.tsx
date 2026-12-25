// Screen 08, Your bundle is ready: the API's bundle summary, with the pack's source words and colours,
// a card for each thing the expert should know, the files table and one main action.
import { useEffect, useRef, useState, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { humanise } from "../../foundation/i18n";
import { errorMessage } from "../../foundation/lib/errors";
import { useBusy } from "../../foundation/lib/useBusy";
import { useCaseFrame } from "../../foundation/lib/caseFrame";
import { screenPath } from "../../foundation/lib/screens";
import { useCaseJobs, useOnCaseChange, type LiveJob } from "../../foundation/lib/sse";
import { useResource } from "../../foundation/lib/useResource";
import { api, ApiError, unwrap, type Schemas } from "../../foundation/platform-client";
import { Button, cx, IconTile, LinkButton, LoadError, Loading, Notice, PageLinks, ProgressBar, SectionIcon, TextField, TextLink } from "../../foundation/ui";
import { formatDay } from "../../foundation/i18n/dates";
import { can, casePath, documentsOf, requestLabel, sourceWord, recordsWithoutPages } from "./data";
import { formatNumber, languageName, pageList } from "./format";
import { AlertIcon, CopyIcon, MicIcon, OtherPersonIcon, PageIcon, SearchIcon } from "./icons";
import { SourceStack } from "./SourceStack";
import { w, wn, type WordKey } from "./words";

const UNKNOWN_COLOUR = "#8A948E";
const UNOPENED_WORDS: Record<string, WordKey> = {
  locked: "bundle.unopened_locked",
  infected: "bundle.unopened_infected",
  too_many_pages: "bundle.unopened_too_many_pages",
}; // anything else a file could not be opened for reads as damaged
const RETRY_JOB = "retry_unread_pages"; // its counts come live from the case stream

/** The progress of a "Try these pages again" run, as the server counted it: pages dealt with of pages tried. */
function RetryNotice({ retry, live, locale }: { retry: Schemas["RetryProgress"] | null; live: LiveJob | null; locale: string }) {
  const total = live?.step_total ?? retry?.total ?? 0;
  if (!retry || total <= 0) return <Notice tone="info"><p>{w("bundle.trying_again")}</p></Notice>;
  const handled = live?.step_total ? (live.step_done ?? 0) : retry.done + retry.failed;
  const label = w("bundle.retry_progress", {
    done: formatNumber(handled, locale),
    total: formatNumber(total, locale),
    // Never 100% until the run has finished (rounding up must not say "done" early).
    percent: formatNumber(Math.min(99, Math.round((handled / total) * 100)), locale),
  });
  return (
    <Notice tone="info">
      <p><strong>{label}</strong></p>
      <ProgressBar value={handled} max={total} label={label} />
      {retry.failed > 0 && <p>{wn("bundle.retry_failed", retry.failed, locale)}</p>}
    </Notice>
  );
}

const noFactsPage = (page: number) => w("bundle.no_facts_page", { page });

export function BundleReady() {
  const { item, pack } = useCaseFrame();
  const caseId = item.id;
  const found = useResource(async () => {
    const path = casePath(caseId);
    const [summary, missing] = await Promise.all([
      unwrap(api.GET("/v1/cases/{case_id}/bundle/summary", path)),
      unwrap(api.GET("/v1/cases/{case_id}/missing-items", path)),
    ]);
    return { summary, missing: missing.still_missing ?? [] };
  }, [caseId]);
  const again = useBusy();
  const [retryError, setRetryError] = useState(false);
  const [allowanceRefused, setAllowanceRefused] = useState(false);
  // The run's own flags decide when the server sent them: a paused run is not moving, so it is not asked about again.
  const run = found.data?.summary.retry ?? null;
  const usedUp = run?.allowance_used_up === true || allowanceRefused;
  const paused = run?.paused === true;
  const retrying = run ? run.running : found.data?.summary.retrying === true;
  const reload = found.reload;

  // While the pages are being tried again, look again when a job on the case moves on; the counts come live.
  useOnCaseChange(retrying ? caseId : null, reload);
  const retryJob = useCaseJobs(retrying ? caseId : null)?.find((j) => j.kind === RETRY_JOB && j.status === "running") ?? null;

  const navigate = useNavigate();
  async function readPages() {
    setRetryError(false);
    await again.run(async () => {
      try {
        await unwrap(api.POST("/v1/cases/{case_id}/process", casePath(caseId)));
        navigate(`/cases/${caseId}/preparing`);
      } catch {
        setRetryError(true);
      }
    });
  }

  async function tryAgain() {
    setRetryError(false);
    await again.run(async () => {
      try {
        await unwrap(api.POST("/v1/cases/{case_id}/transcript/retry", casePath(caseId)));
        found.reload();
      } catch (error) {
        // The server refuses while the case is over its allowance: the same line as when the summary says so.
        if (error instanceof ApiError && error.code === "allowance_used_up") setAllowanceRefused(true);
        else setRetryError(true);
      }
    });
  }

  if (found.error) return <div className="av-page"><LoadError onRetry={found.reload} /></div>;
  if (!found.data) return <div className="av-page"><Loading /></div>;
  const { missing } = found.data;
  const s = found.data.summary;
  const locale = pack.locale;
  const num = (n: number) => formatNumber(n, locale);
  const base = `/cases/${caseId}/bundle`;

  const unopened = s.unopened_documents ?? [];
  const unopenedCard = unopened.length > 0 && (
    <Card
      icon={<AlertIcon />}
      tone="amber"
      title={wn("bundle.unopened", unopened.length, locale)}
      action={requestLabel(pack) && can(item, "request.draft") ? <LinkButton to={`${base}/ask`} variant="secondary">{requestLabel(pack)}</LinkButton> : undefined}
    >
      <ul className="pl-missing">
        {unopened.map((d) => (
          <li key={d.id}>{w(UNOPENED_WORDS[d.unreadable_reason ?? ""] ?? "bundle.unopened_damaged", { name: d.filename })}</li>
        ))}
      </ul>
      <p>{w("bundle.unopened_note")}</p>
    </Card>
  );

  if (s.pages === 0) {
    const state = recordsWithoutPages(s, pack);
    const addPapers = can(item, "case.upload") ? screenPath("add_papers", { caseId }) : null;
    const addButton = addPapers && <LinkButton to={addPapers}>{w("bundle.add_records")}</LinkButton>;
    if (state === "none") {
      return (
        <div className="av-page av-stack">
          <h1>{w("bundle.records_title")}</h1>
          <Notice><p>{w("bundle.none_yet")}</p></Notice>
          {addButton ?? <Notice><p>{w("bundle.waiting_for_records")}</p></Notice>}
          {unopenedCard}
        </div>
      );
    }
    if (state === "unreadable") {
      return (
        <div className="av-page av-stack">
          <h1>{w("bundle.unreadable_title")}</h1>
          {unopenedCard}
          {addButton}
        </div>
      );
    }
    return (
      <div className="av-page av-stack">
        <h1>{w("bundle.preparing_title")}</h1>
        {/* With nothing running, screen 07 would send straight back here. */}
        {s.processing === false ? (
          can(item, "case.upload") && (
            <>
              {retryError && <p role="alert" className="av-field__error">{w("bundle.try_again_error")}</p>}
              <Button busy={again.busy} disabled={again.busy} onClick={() => void readPages()}>{w("bundle.start_again")}</Button>
            </>
          )
        ) : (
          <LinkButton to={`/cases/${caseId}/preparing`}>{w("bundle.to_preparing")}</LinkButton>
        )}
        {unopenedCard}
      </div>
    );
  }

  const notProcessed = s.failed_pages;
  const last = Math.max(s.pages, ...s.versions.map((v) => v.last_page_no ?? 0));
  const suggested = s.quarantine_suggestions ?? [];
  const setAside = s.quarantined ?? [];
  const exhibits = s.exhibits ?? [];
  const foreign = s.foreign_language ?? [];
  const label = requestLabel(pack);
  const reader = screenPath("reader", { caseId }) ?? `/cases/${caseId}`;
  const kind = exhibits.length > 0 && exhibits.every((e) => e.media_type.startsWith("audio/")) ? "audio" : "other";
  const keptParts = [exhibits.length > 0 && wn(`bundle.kept_${kind}`, exhibits.length, locale), foreign.length > 0 && wn("bundle.not_english", foreign.length, locale)].filter(Boolean) as string[];
  const keptTitle = keptParts.length > 1 ? w("bundle.and", { first: keptParts[0], second: keptParts[1] }) : w("bundle.sentence", { text: keptParts[0] });

  return (
    <div className="av-page">
      <h1>{w(notProcessed > 0 && !retrying ? "bundle.title_partial" : "bundle.title")}</h1>
      {retrying && <RetryNotice retry={s.retry ?? null} live={retryJob} locale={locale} />}
      {paused && (
        <Notice tone="info">
          <p>{w(usedUp ? "bundle.retry_allowance_used_up" : run?.pause_reason === "cost_guard" ? "bundle.retry_paused_cost_guard" : "bundle.retry_paused")}</p>
          {can(item, "page.read") && !usedUp && (
            <>
              {retryError && <p role="alert" className="av-field__error">{w("bundle.try_again_error")}</p>}
              <Button busy={again.busy} disabled={again.busy} onClick={() => void tryAgain()}>{w("bundle.try_again")}</Button>
            </>
          )}
        </Notice>
      )}
      {!retrying && !paused && s.retry && notProcessed === 0 && <Notice tone="info"><p>{w("bundle.retry_all_done")}</p></Notice>}
      {(s.unread_pages?.length ?? 0) > 0 && (
        <Notice tone="warning">
          <p><strong>{wn("bundle.unread", s.unread_pages!.length, locale, { pages: pageList(s.unread_pages!, locale) })}</strong></p>
          {s.processing ? (
            <>
              <p>{w("bundle.unread_reading")}</p>
              <LinkButton to={`/cases/${caseId}/preparing`} variant="secondary">{w("bundle.see_progress")}</LinkButton>
            </>
          ) : (
            <>
              <p>{w("bundle.unread_note")}</p>
              {can(item, "case.upload") && (
                <>
                  {retryError && <p role="alert" className="av-field__error">{w("bundle.try_again_error")}</p>}
                  <Button busy={again.busy} disabled={again.busy} onClick={() => void readPages()}>{w("bundle.read_unread")}</Button>
                </>
              )}
            </>
          )}
        </Notice>
      )}
      {(s.unread_copies ?? 0) > 0 && (s.unread_pages?.length ?? 0) === 0 && !s.processing && can(item, "case.upload") && (
        <Notice tone="info">
          <p>{wn("bundle.unread_copies", s.unread_copies!, locale)}</p>
          {retryError && <p role="alert" className="av-field__error">{w("bundle.try_again_error")}</p>}
          <Button variant="secondary" busy={again.busy} disabled={again.busy} onClick={() => void readPages()}>{w("bundle.read_copies")}</Button>
        </Notice>
      )}
      {!retrying && !paused && notProcessed > 0 && (
        <Notice tone="warning">
          <p><strong>{wn("bundle.not_processed", notProcessed, locale)}</strong></p>
          {s.retry && <p>{wn("bundle.retry_left", notProcessed, locale)}</p>}
          <p>{w("bundle.not_processed_note")}</p>
          {can(item, "page.read") && (
            <>
              {retryError && <p role="alert" className="av-field__error">{w("bundle.try_again_error")}</p>}
              <Button busy={again.busy} disabled={again.busy} onClick={() => void tryAgain()}>{w("bundle.try_again")}</Button>
            </>
          )}
        </Notice>
      )}
      {(s.no_facts?.count ?? 0) > 0 && (
        <Notice tone="warning">
          <p><strong>{wn("bundle.no_facts", s.no_facts!.count, locale)}</strong></p>
          <PageLinks label={noFactsPage} title={w("bundle.no_facts_failed")} pages={s.no_facts!.failed_pages ?? []} caseId={caseId} />
          <PageLinks label={noFactsPage} title={w("bundle.no_facts_empty")} pages={s.no_facts!.empty_pages ?? []} caseId={caseId} />
        </Notice>
      )}
      <div className="pl-ready">
        <section className="av-card pl-sources">
          <SourceBar pack={pack} caseId={caseId} bySource={s.by_source} />
        </section>
        <div className="pl-cards">
          <Card icon={<PageIcon />} title={w("bundle.numbered", { pages: num(s.pages), last: num(last) })}>
            <p>{w("bundle.numbered_note", { last: num(last) })}</p>
          </Card>
          {s.duplicates > 0 && (
            <Card icon={<CopyIcon />} title={wn("bundle.copies", s.duplicates, locale)} action={<TextLink to={`${base}/copies`}>{w("bundle.see_copies")}</TextLink>} />
          )}
          {suggested.length > 0 && (
            <Card icon={<OtherPersonIcon />} tone="amber" title={wn("bundle.other_person", suggested.length, locale)}>
              <p>{w("bundle.other_person_note", { pages: pageList(suggested.map((q) => q.page_no), locale) })}</p>
              {can(item, "page.quarantine") && (
                <LinkButton to={`${base}/not-this-patient`} variant="secondary">{w("bundle.check")}</LinkButton>
              )}
            </Card>
          )}
          {setAside.length > 0 && <Card icon={<OtherPersonIcon />} title={wn("bundle.set_aside", setAside.length, locale)} />}
          {(exhibits.length > 0 || foreign.length > 0) && (
            <Card icon={<MicIcon />} tone="grey" title={keptTitle}>
              <p>
                {exhibits.length > 0 && wn(`bundle.kept_note_${kind}`, exhibits.length, locale)}
                {exhibits.length > 0 && foreign.length > 0 && " "}
                {foreign.length > 0 &&
                  wn("bundle.translate", foreign.length, locale, {
                    pages: foreign.map((f) => w("bundle.foreign_page", { page: num(f.page_no), language: languageName(f.language, locale) })).join("; "),
                  })}
              </p>
            </Card>
          )}
          {unopenedCard}
          {s.straightened > 0 && <Card icon={<PageIcon />} tone="grey" title={wn("bundle.straightened", s.straightened, locale)} />}
          {s.unreadable > 0 && (
            <Card icon={<SearchIcon />} tone="amber" title={wn("bundle.unreadable", s.unreadable, locale)}>
              <p>{w("bundle.unreadable_note")}</p>
            </Card>
          )}
          {(missing.length > 0 || s.gaps > 0) && (
            <Card
              icon={<AlertIcon />}
              tone="amber"
              title={missing.length > 0 ? wn("bundle.missing", missing.length, locale) : wn("bundle.gaps", s.gaps, locale)}
              below={
                <>
                  {missing.length > 0 && (
                    <>
                      <ul className="pl-missing">
                        {missing.map((m) => (
                          <li key={m.id}>
                            {w(m.reference_date ? "bundle.missing_item_dated" : "bundle.missing_item", {
                              page: num(m.citing_page_no),
                              what: m.description,
                              date: m.reference_date ? formatDay(m.reference_date, locale) : "",
                            })}
                          </li>
                        ))}
                      </ul>
                      {s.gaps > 0 && <p>{wn("bundle.gaps", s.gaps, locale)}</p>}
                    </>
                  )}
                  {label && can(item, "request.draft") && <LinkButton to={`${base}/ask`} variant="secondary">{label}</LinkButton>}
                </>
              }
            />
          )}
        </div>
      </div>

      {s.versions.length > 1 && (
        <section className="av-card pl-section">
          <SectionIcon glyph="folder" />
          <h2>{w("bundle.deliveries")}</h2>
          <ul className="pl-plain pl-hairlines">
            {s.versions.map((v) => (
              <li key={v.bundle_version}>
                {v.first_page_no == null || v.last_page_no == null
                  ? w("bundle.delivery_unnumbered", { n: v.bundle_version })
                  : w("bundle.delivery", { n: v.bundle_version, first: num(v.first_page_no), last: num(v.last_page_no) })}
              </li>
            ))}
          </ul>
        </section>
      )}

      <section className="av-card pl-section pl-files">
        <h2 className="av-visually-hidden">{w("bundle.files")}</h2>
        <table className="pl-table">
          <thead>
            <tr>
              <th scope="col">{w("bundle.file")}</th>
              <th scope="col">{w("bundle.pages")}</th>
              <th scope="col">{w("bundle.how")}</th>
              <th scope="col">{w("bundle.received")}</th>
            </tr>
          </thead>
          <tbody>
            {documentsOf(s).map((d) => (
              <FileRow key={d.id} doc={d} caseId={caseId} canEdit={can(item, "case.upload")} locale={locale} onSaved={found.reload} />
            ))}
          </tbody>
        </table>
      </section>

      <div className="pl-actions">
        <LinkButton to={reader} arrow>{w("bundle.start")}</LinkButton>
      </div>
    </div>
  );
}

interface CardProps {
  icon: ReactNode;
  title: string;
  tone?: "amber" | "grey";
  /** A link or button at the right of the card. */
  action?: ReactNode;
  children?: ReactNode;
  /** Goes under the title row, lined up with the text. */
  below?: ReactNode;
}

function Card({ icon, title, tone, action, children, below }: CardProps) {
  return (
    <section className={cx("av-card", "pl-card", tone === "amber" && "av-notice av-notice--amber")}>
      <div className="pl-card__row">
        <IconTile tone={tone ?? "mint"}>{icon}</IconTile>
        <div className="pl-card__text">
          <h2 className="pl-card__title">{title}</h2>
          {children}
        </div>
        {action}
      </div>
      {below && <div className="pl-card__below">{below}</div>}
    </section>
  );
}

type SourceRow = Schemas["BundleSummary"]["by_source"][number];

function SourceBar({ pack, caseId, bySource }: { pack: Schemas["CasePack"]; caseId: string; bySource: SourceRow[] }) {
  const types = pack.source_types as Array<{ key: string; colour?: string }>;
  const order = (key: string) => {
    const i = types.findIndex((t) => t.key === key);
    return i < 0 ? types.length : i;
  };
  const rows = bySource.filter((r) => r.pages > 0).map((r) => ({ key: r.source_type ?? "", pages: r.pages, first: r.first_page_no })).sort((a, b) => order(a.key) - order(b.key));
  const colour = (key: string) => types.find((t) => t.key === key)?.colour ?? UNKNOWN_COLOUR;
  const label = (key: string) => (key ? (sourceWord(pack, key) ?? humanise(key)) : w("bundle.source_unknown"));
  const locale = pack.locale;
  const format = (n: number) => formatNumber(n, locale);
  const unit = (n: number) => wn("bundle.tile_unit", n, locale);
  return (
    <>
      <SourceStack
        label={w("bundle.sources")}
        rows={rows.map((r) => ({
          key: r.key,
          pages: r.pages,
          colour: colour(r.key),
          label: label(r.key),
          open:
            r.first == null
              ? undefined
              : { to: `/cases/${caseId}/read/${r.first}`, name: w("bundle.open_source", { source: label(r.key), count: format(r.pages), unit: unit(r.pages), page: format(r.first) }) },
        }))}
        format={format}
        unit={unit}
      />
      {rows.some((r) => r.first != null) && <p className="pl-note">{w("bundle.open_source_hint")}</p>}
    </>
  );
}

type Doc = Schemas["Document"];

function FileRow({ doc: d, caseId, canEdit, locale, onSaved }: { doc: Doc; caseId: string; canEdit: boolean; locale: string; onSaved: () => void }) {
  const [open, setOpen] = useState(false);
  const [how, setHow] = useState(d.obtained_how ?? "");
  const [when, setWhen] = useState(d.received_on ?? "");
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const save = useBusy();
  const form = useRef<HTMLFormElement>(null);
  // Opened from a button that may be far up the table: bring the form into view, ready to type in.
  useEffect(() => {
    if (!open) return;
    form.current?.querySelector("input")?.focus();
    form.current?.scrollIntoView?.({ block: "nearest" });
  }, [open]);
  const pages = d.pages != null ? formatNumber(d.pages, locale) : d.kind !== "records" ? w("home.not_numbered") : w("bundle.not_given");
  const empty = !d.obtained_how && !d.received_on;
  const button = (label: string, aria: "bundle.add_aria" | "bundle.change_aria") =>
    canEdit && !open ? (
      <Button variant="secondary" aria-label={w(aria, { name: d.filename })} onClick={() => { setError(null); setSaved(false); setHow(d.obtained_how ?? ""); setWhen(d.received_on ?? ""); setOpen(true); }}>{label}</Button>
    ) : null;

  async function submit() {
    const body: { obtained_how?: string | null; received_on?: string | null } = {};
    if (how !== (d.obtained_how ?? "")) body.obtained_how = how.trim() || null;
    if (when !== (d.received_on ?? "")) body.received_on = when || null;
    if (!how.trim() && !when && empty) { setError(w("bundle.details_empty")); return; }
    if (Object.keys(body).length === 0) { setOpen(false); return; }
    setError(null);
    await save.run(async () => {
      try {
        await unwrap(api.PATCH("/v1/cases/{case_id}/documents/{document_id}", { params: { path: { case_id: caseId, document_id: d.id } }, body }));
        setOpen(false);
        setSaved(true);
        onSaved();
      } catch (e) {
        setError(e instanceof ApiError && e.extra.field === "received_on" ? w("bundle.date_future") : errorMessage(e));
      }
    });
  }

  const change = empty ? null : button(w("bundle.change"), "bundle.change_aria");
  return (
    <>
      <tr>
        <th scope="row" className="pl-strong">{d.filename}</th>
        <td className="av-mono">{pages}</td>
        <td>
          {d.obtained_how ?? w("bundle.not_added")}
          {empty && canEdit && !open && " "}
          {empty && button(w("bundle.add"), "bundle.add_aria")}
        </td>
        <td>
          {d.received_on ? formatDay(d.received_on, locale) : w("bundle.not_added")}
          {change}
          {saved && <span role="status" className="pl-note">{w("bundle.saved")}</span>}
        </td>
      </tr>
      {open && (
        <tr>
          <td colSpan={4}>
            <form ref={form} className="av-stack pl-details" onSubmit={(e) => { e.preventDefault(); void submit(); }}>
              <TextField label={w("bundle.date_received")} name="received_on" type="date" value={when} onChange={(e) => setWhen(e.currentTarget.value)} />
              <TextField label={w("bundle.how_obtained")} name="obtained_how" hint={w("bundle.how_obtained_hint")} maxLength={200} value={how} onChange={(e) => setHow(e.currentTarget.value)} />
              {error && <p role="alert" className="av-field__error">{error}</p>}
              <div className="pl-actions">
                <Button variant="secondary" type="button" disabled={save.busy} onClick={() => setOpen(false)}>{w("bundle.cancel")}</Button>
                <Button type="submit" busy={save.busy} disabled={save.busy}>{save.busy ? w("bundle.saving") : w("bundle.save")}</Button>
              </div>
            </form>
          </td>
        </tr>
      )}
    </>
  );
}
