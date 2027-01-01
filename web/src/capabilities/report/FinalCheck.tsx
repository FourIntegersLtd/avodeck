// S17 Final check (docs/design/screens/S17-FinalCheck.dc.html) with S18 on the same screen: "Check my report" checks the
// report, first making a new draft (and saying which) only when it is out of date; what failed, each with a way to the exact
// place; what passed, folded; tone and expertise warnings as places in the report (never edits); the colleague
// spot-check behind one link; and, once nothing fails, signing.
import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { humanise, t } from "../../foundation/i18n";
import { useCaseFrame } from "../../foundation/lib/caseFrame";
import { errorAction, errorMessage, type ErrorAction } from "../../foundation/lib/errors";
import { kindWord } from "../../foundation/lib/packWords";
import { screenPath } from "../../foundation/lib/screens";
import { useResource } from "../../foundation/lib/useResource";
import { api, ApiError, ifMatch, unwrap, type Schemas } from "../../foundation/platform-client";
import { Button, Callout, Checkbox, LinkButton, LoadError, Loading, Notice, SectionIcon, TextField } from "../../foundation/ui";
import { longDate, useLocale, useSectionName, useWaiting, versionTag } from "./shared";
import { Acknowledge, AfterSigning, SignBlocked, SignPanel, type Unmet } from "./SignSend";
import { w } from "./words";

type Check = Schemas["FinalCheckOut"];
type Result = Schemas["CheckResult"];
const WARNING_TYPES = ["uncited_fact", "loaded_language", "outside_expertise"] as const;
const ERRORS = { not_built: "report.check.no_build" };
type FixAt = { screen: string; item: string; sentence?: number | null };

/** The exact place a "Fix it" opens: the question (and sentence) on the opinion screen, the section on the report,
 * the page on the reading screen. Null when the fix is to check again, on this screen. */
function fixPath(fix: FixAt, caseId: string): string | null {
  if (fix.screen === "S16" && fix.item === "build") return null;
  if (fix.screen === "S09" && fix.item === "spot_check") return `/cases/${caseId}/read/reading-order?group=none`; // the group the check is drawn from
  if (fix.screen === "S07") return screenPath("preparing", { caseId, params: {} }) ?? `/cases/${caseId}`;
  const params: Record<string, string> = fix.screen === "S09" && /^\d+$/.test(fix.item) ? { item: fix.item, page: fix.item } : { item: fix.item };
  const path = screenPath(fix.screen, { caseId, params }) ?? `/cases/${caseId}`;
  const query = new URLSearchParams();
  if ((fix.screen === "S15" || fix.screen === "opinion") && fix.item) query.set("q", fix.item);
  if (fix.sentence != null) query.set("sentence", String(fix.sentence));
  if (fix.screen === "S16" && fix.item !== "page_limit" && fix.item !== "lint") query.set("item", fix.item);
  return query.size && !path.includes("?") ? `${path}?${query}` : path;
}

/** A check's name: the pack's text, else the pack's word for a fact kind of that name, else the key in plain words. */
function useResultName() {
  const { pack } = useCaseFrame();
  return (r: Result) => r.text ?? (t(`report.check.name.${r.key}`, {}, "") || kindWord(pack, r.key));
}
/** What the link to put a check right says: the issues screen by its own name, since that is where to go. */
const fixLabel = (fix: FixAt | null | undefined) => (fix?.screen === "issues" ? w("check.fix_issues") : w("check.fix"));
const UNITS = ["fact", "quote", "page", "question", "guideline", "figure", "entry"] as const;
/** The code's words, which differ when the same code sends the expert to the issues. */
const said = (r: Result) => (r.code === "checking_stopped" && (r.fixes[0] ?? r.fix)?.screen === "issues" ? `${r.code}_issues` : r.code);
/** The pack's own line for a check, else the screen's line for a core check (none for a check it does not know).
 * `size`: how many entries the check of the entries with no link found asks for, as the server says. */
const explanation = (r: Result, size: number) => r.explain ?? ((r.code && t(`report.check.explain.${r.key}.${said(r)}`, { size }, "")) || t(`report.check.explain.${r.key}`, { size }, ""));

/** "214 facts" or "1,231 of 1,231 pages"; just the number for a unit this screen has no word for. */
function counted(r: Result, locale: string): string | null {
  if (r.checked == null) return r.count > 0 ? String(r.count) : null;
  const unit = (UNITS as readonly string[]).includes(r.unit ?? "") ? w(`check.unit.${r.unit as (typeof UNITS)[number]}`, { count: r.total ?? r.checked }) : null;
  const checked = r.checked.toLocaleString(locale);
  if (!unit) return checked;
  return r.total != null ? w("check.counted_of", { checked, total: r.total.toLocaleString(locale), unit }) : w("check.counted", { checked, unit });
}

async function latest(caseId: string): Promise<Check | null> {
  try {
    return await unwrap(api.GET("/v1/cases/{case_id}/report/final-check/latest", { params: { path: { case_id: caseId } } }));
  } catch (err) {
    if (err instanceof ApiError && err.code === "not_found") return null;
    throw err;
  }
}

function AlertIcon() {
  return (
    <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true" focusable="false">
      <circle cx="12" cy="12" r="9" />
      <path d="M12 7.5v5.5M12 16.5v.01" />
    </svg>
  );
}

/** What the AI screening left: the pages it marked as possibly linked to an issue that are not opened, by number
 * only, and the warning when the share it marked clearly linked is over the pack's limit. Neither stops signing. */
function Screening({ caseId, facts }: { caseId: string; facts: Schemas["ScreeningFacts"] }) {
  const pages = facts.may_pages;
  return (
    <>
      {facts.share_clear != null && facts.share_screened != null && (
        <Notice tone="amber"><p>{w("check.share", { clear: facts.share_clear, screened: facts.share_screened })}</p></Notice>
      )}
      {pages.length > 0 && (
        <section className="rp-warned" aria-labelledby="may-title">
          <h3 id="may-title">{w("check.may.title")}</h3>
          <p className="av-muted">{w("check.may.body", { count: pages.length, total: pages.length })}</p>
          <ul className="rp-passed" aria-label={w("check.may.pages_label")}>
            {pages.map((n) => (
              <li key={n}><Link className="av-text-link" to={fixPath({ screen: "S09", item: String(n) }, caseId) ?? ""}>{w("check.page", { page: n })}</Link></li>
            ))}
          </ul>
        </section>
      )}
    </>
  );
}

/** `signing` is the sign address: the same screen, saying what still stops the report being signed. */
export function FinalCheck({ signing = false }: { signing?: boolean }) {
  const { caseId = "" } = useParams();
  const found = useResource(() => latest(caseId), [caseId]);
  const report = useResource(() => unwrap(api.GET("/v1/cases/{case_id}/report", { params: { path: { case_id: caseId } } })), [caseId], { cache: "report/FinalCheck#FinalCheck:report" });
  const pack = useResource(() => unwrap(api.GET("/v1/cases/{case_id}/pack", { params: { path: { case_id: caseId } } })), [caseId], { cache: "report/FinalCheck#FinalCheck:pack" });
  const wait = useWaiting(() => { found.reload(); report.reload(); }, found.data?.id ?? null);
  const nameOf = useResultName();
  const [error, setError] = useState<string | null>(null);
  const [action, setAction] = useState<ErrorAction | null>(null);
  const [showPassed, setShowPassed] = useState(false);
  const [spotOpen, setSpotOpen] = useState(false);
  const [refused, setRefused] = useState<string | null>(null); // why the last signature was refused
  const locale = useLocale();

  const run = async () => {
    setError(null);
    setAction(null);
    try {
      await unwrap(api.POST("/v1/cases/{case_id}/report/final-check", { params: { path: { case_id: caseId }, query: { build: true } } }));
      wait.start();
    } catch (err) {
      setError(errorMessage(err, ERRORS));
      setAction(errorAction(err, caseId));
    }
  };

  // Only a check the person starts clears why a signature was refused: the one run for them must not.
  const checkAgain = () => {
    setRefused(null);
    return run(); // the button is busy until this settles
  };

  // "Check my report" on Your report arrives asking for a run, and a result older than the report is run again (N-024).
  // The history entry then drops the request, so a reload or Back does not ask again (R4-05).
  const location = useLocation();
  const navigate = useNavigate();
  const asked = (location.state as { run?: boolean } | null)?.run === true;
  const mayBuild = useCaseFrame().item.allowed_actions.includes("report.build");
  const ran = useRef(false);
  const draft = report.data !== undefined && (report.data?.version?.status ?? "draft") === "draft";
  const due = mayBuild && draft && found.data !== undefined && !!pack.data && (asked || (!!found.data && !found.data.current));
  useEffect(() => {
    if (!due || ran.current) return;
    ran.current = true;
    if (asked) navigate(location.pathname + location.search, { replace: true, state: null });
    void run();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [due]);

  const problem = found.error || report.error || pack.error;
  if (problem) return <div className="av-page"><LoadError onRetry={() => { found.reload(); report.reload(); pack.reload(); }} /></div>;
  if (found.data === undefined || report.data === undefined || !pack.data) return <div className="av-page"><Loading /></div>;
  const version = report.data?.version ?? null;
  if (version && version.status !== "draft") return <AfterSigning caseId={caseId} version={version} onChanged={report.reload} />;
  const check = found.data ?? null;
  const { declarations } = pack.data;
  const size = check?.spot_check_sample_size ?? 0;
  const failed = check?.failed ?? [];
  const notRun = check?.not_run ?? [];
  const passed = check?.passed_checks ?? [];
  const warned = check?.warned ?? [];
  const ready = !!check?.ready && !!version;
  const open = check?.processing?.open ?? [];
  // The title and the lists below all count this one run's results.
  const parts = [
    failed.length > 0 ? w("check.sum.fix", { count: failed.length }) : null,
    w("check.sum.passed", { count: passed.length }),
    notRun.length > 0 ? w("check.sum.not_run", { count: notRun.length }) : null,
    warned.length > 0 ? w("check.sum.warned", { count: warned.length }) : null,
  ].filter(Boolean).join(", ");
  const title = ready ? w("sign.title_ready") : failed.length > 0 ? w("check.title_result", { result: parts }) : w("check.title");

  // The details and signature lines come from the profile, so their two checks are not listed twice.
  const unmet: Unmet[] = [];
  const reportLink = { to: `/cases/${caseId}/report`, link: w("sign.missing.report_link") };
  if (!version) unmet.push({ key: "report", text: w("sign.missing.report"), ...reportLink });
  else if (!check || !check.current) unmet.push({ key: "check", text: w("sign.missing.check"), ...reportLink });
  for (const r of failed.filter((f) => f.key !== "expert_details_complete" && f.key !== "signature_ready")) {
    const fix = r.fixes[0] ?? r.fix;
    unmet.push({ key: r.key, text: r.code === "still_checking" ? w("check.still.title") : nameOf(r), to: fix ? fixPath(fix, caseId) : null, link: fixLabel(fix) });
  }

  return (
    <div className="av-page rp-page rp-page--narrow">
      <div>
        <h1 className="rp-title">{title}</h1>
        {check && failed.length === 0 && <p className="rp-lead">{parts}</p>}
        <p className="rp-lead">{check ? w("check.intro") : w("check.intro_before")}</p>
      </div>
      {error && <Notice tone="error"><p>{error}</p>{action && <LinkButton to={action.to}>{action.label}</LinkButton>}</Notice>}
      {wait.waiting && <Notice tone="mint"><p>{w("check.running")}</p></Notice>}
      {check?.new_draft_no != null && !wait.waiting && <Notice tone="mint"><p>{w(check.new_draft_no === 1 ? "check.first_draft" : "check.new_draft", { n: check.new_draft_no })}</p></Notice>}
      {!check && !wait.waiting && <Notice tone="mint"><p>{w("check.none")}</p></Notice>}
      {check && !check.current && <Notice tone="amber"><p>{w("check.out_of_date")}</p></Notice>}
      {check?.declaration_changed && <Notice tone="amber"><p>{w("check.declaration_changed")}</p></Notice>}

      {refused && <Notice tone="error"><p>{refused}</p></Notice>}
      {open.length > 0 && <StillOpen caseId={caseId} items={open} />}
      {signing && !ready && <SignBlocked caseId={caseId} unmet={unmet} stillOpen={open.length > 0} />}

      {(failed.length > 0 || notRun.length > 0) && (
        <ul className="rp-fixes">
          {failed.map((r) =>
            r.code === "still_checking" ? (
              <li key={r.key} aria-label={w("check.still.title")}>
                <Callout title={w("check.still.title")} icon={<AlertIcon />}>
                  <p>{w("check.still.body")}</p>
                </Callout>
              </li>
            ) : r.key === "required_contents_present" && report.data ? (
              <Contents key={r.key} caseId={caseId} result={r} items={report.data.checklist.items} />
            ) : (
              <Failed key={r.key} caseId={caseId} result={r} size={size} declarations={declarations} />
            ),
          )}
          {notRun.map((r) => (
            <li key={r.key} aria-label={nameOf(r)}>
              <Callout title={<Titled lead={w("check.unchecked_title")} name={nameOf(r)} />} icon={<AlertIcon />}>
                <p>{w("check.not_run")}</p>
                {explanation(r, size) && <p>{explanation(r, size)}</p>}
              </Callout>
            </li>
          ))}
        </ul>
      )}
      {passed.length > 0 && (
        <div>
          <button type="button" className="av-text-link rp-linkbtn" aria-expanded={showPassed} onClick={() => setShowPassed(!showPassed)}>{w("check.see_passed")}</button>
          {showPassed && (
            <ul className="rp-passed" aria-label={w("check.passed")}>
              {passed.map((r) => (
                <li key={r.key} aria-label={nameOf(r)} className="rp-passed__row">
                  <svg className="rp-tick" width="22" height="22" viewBox="0 0 24 24" aria-hidden="true" focusable="false" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                    <path d="M5 12.5l4.5 4.5L19 7.5" />
                  </svg>
                  <span className="rp-passed__name">{nameOf(r)}</span>
                  {counted(r, locale) && <span className="av-mono rp-passed__count">{counted(r, locale)}</span>}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      {warned.length > 0 && (
        <section className="rp-warned" aria-labelledby="warned-title">
          <h3 id="warned-title">{w("check.warned")}</h3>
          <p className="av-muted">{w("check.warned_intro")}</p>
          <ul className="rp-fixes">
            {warned.map((r) => (
              <Failed key={r.key} caseId={caseId} result={r} size={size} declarations={declarations} lead={w("check.warned_title")} />
            ))}
          </ul>
        </section>
      )}
      {check && check.warnings.length > 0 && <Warnings caseId={caseId} warnings={check.warnings} />}
      {check?.warnings_status === "pending" && <p className="av-muted">{w("check.warnings_pending")}</p>}
      {check?.warnings_status === "not_run" && <p className="av-muted">{w("check.warnings_not_run")}</p>}

      {check?.screening && <Screening caseId={caseId} facts={check.screening} />}

      {ready && version && <SignPanel signing={signing} caseId={caseId} version={version} declarations={declarations} onDone={() => { setRefused(null); report.reload(); }} onCheckAgain={() => void checkAgain()} onRefused={(message) => { setRefused(message); found.reload(); }} />}

      {spotOpen && <SpotCheck caseId={caseId} />}

      <div className="rp-bar">
        <div className="rp-bar__actions">
          <button type="button" className="av-text-link rp-linkbtn" aria-expanded={spotOpen} onClick={() => setSpotOpen(!spotOpen)}>{w("check.spot")}</button>
        </div>
        <div className="rp-bar__actions">
          {ready ? (
            <Button variant="link" className="av-text-link rp-linkbtn" onClick={checkAgain} disabled={wait.waiting}>{w("check.run")}</Button>
          ) : (
            <>
              {failed.length > 0 && <span className="av-muted">{w("check.fix_first", { count: failed.length })}</span>}
              <Button onClick={checkAgain} disabled={wait.waiting}>{w("check.run")}</Button>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

/** The server's codes for what is open (`report/manifest.py`), each with its line. */
const OPEN_WORDS: Record<NonNullable<Check["processing"]>["open"][number]["code"], Parameters<typeof w>[0]> = {
  processing_incomplete: "check.open.processing_incomplete",
  failed_page_unchecked: "check.open.failed_page_unchecked",
  failed_page_cited: "check.open.failed_page_cited",
  open_conflict: "check.open.open_conflict",
  open_duplicate: "check.open.open_duplicate",
  open_incomplete: "check.open.open_incomplete",
  late_facts_unacknowledged: "check.open.late_facts_unacknowledged",
  region_undecided: "check.open.region_undecided",
};

const PAGES_SHOWN = 50;

/** What the page manifest says still stops a signature (ADR 0050), each page a way to it. */
function StillOpen({ caseId, items }: { caseId: string; items: NonNullable<Check["processing"]>["open"] }) {
  const locale = useLocale();
  return (
    <section aria-labelledby="open-title">
      <h2 id="open-title" className="rp-card__title">{w("check.open_title")}</h2>
      <ul className="rp-fixes" aria-labelledby="open-title">
        {items.map((item) => (
          <li key={item.code}>
            <Callout title={<span>{w(OPEN_WORDS[item.code])}</span>} icon={<AlertIcon />}>
              {item.pages.length > PAGES_SHOWN && <p>{w("check.open.first", { shown: PAGES_SHOWN, total: item.pages.length.toLocaleString(locale) })}</p>}
              <div className="rp-pages">
                {item.pages.slice(0, PAGES_SHOWN).map((page) => (
                  <Link key={page} className="av-text-link rp-pages__link" to={fixPath({ screen: "S09", item: String(page) }, caseId)!}>{w("check.page", { page })}</Link>
                ))}
              </div>
            </Callout>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** "Your report has every part the court asks for": the expert ticks the parts it covers, here (U-065). */
function Contents({ caseId, result, items }: { caseId: string; result: Result; items: Schemas["ReportOut"]["checklist"]["items"] }) {
  const nameOf = useResultName();
  const settings = useResource(() => unwrap(api.GET("/v1/cases/{case_id}/report/settings", { params: { path: { case_id: caseId } } })), [caseId]);
  // Ticks show at once and save one at a time, each from the version the last save answered with (N-043).
  const [wanted, setWanted] = useState<string[] | null>(null);
  const next = useRef<string[] | null>(null);
  const saved = useRef<Schemas["SettingsOut"] | null>(null);
  const queue = useRef(Promise.resolve());
  const [error, setError] = useState<string | null>(null);
  const addressed = wanted ?? settings.data?.addressed ?? null;
  const save = async () => {
    const at = saved.current ?? settings.data;
    const body = next.current;
    if (!at || !body) return;
    try {
      saved.current = await unwrap(api.PATCH("/v1/cases/{case_id}/report/settings", { params: { path: { case_id: caseId } }, body: { addressed: body }, headers: ifMatch(versionTag(at.version)) }));
    } catch (err) {
      next.current = null;
      saved.current = null;
      setWanted(null);
      settings.reload();
      setError(errorMessage(err, ERRORS));
    }
  };
  const toggle = (key: string, on: boolean) => {
    if (!addressed) return;
    setError(null);
    const from = next.current ?? addressed;
    next.current = on ? [...from, key] : from.filter((k) => k !== key);
    setWanted(next.current);
    queue.current = queue.current.then(save);
  };
  return (
    <li aria-label={nameOf(result)}>
      <Callout title={<Titled lead={w("check.failed_title")} name={nameOf(result)} />} icon={<AlertIcon />}>
        {items.some((entry) => entry.automatic && !entry.done) && (
          <>
            <p>{w("check.contents_missing")}</p>
            <ul className="av-report-list">
              {items.filter((entry) => entry.automatic && !entry.done).map((entry) => (
                <li key={entry.key} className="av-report-item">
                  <LinkButton variant="secondary" to={`/cases/${caseId}/report?item=${entry.section}`}>{w("check.contents_write", { part: entry.text ?? humanise(entry.key) })}</LinkButton>
                </li>
              ))}
            </ul>
          </>
        )}
        {items.some((entry) => !entry.automatic) && <p>{w("check.contents_intro")}</p>}
        {error && <Notice tone="error"><p>{error}</p></Notice>}
        {addressed && items.filter((entry) => !entry.automatic).map((entry) => (
          <Checkbox key={entry.key} label={entry.text ?? humanise(entry.key)} checked={addressed.includes(entry.key)} onChange={(e) => toggle(entry.key, e.target.checked)} />
        ))}
      </Callout>
    </li>
  );
}

/** A check's name is what should be true, so its card says first that it is not (N-024). */
function Titled({ lead, name }: { lead: string; name: string }) {
  return (
    <>
      <span>{lead}</span> <span>{name}</span>
    </>
  );
}

/** The pages the named expert still has to read, folded: the server links to at most the first fifty. */
function PagesToRead({ caseId, result }: { caseId: string; result: Result }) {
  const locale = useLocale();
  const total = result.count.toLocaleString(locale);
  return (
    <details className="rp-fold">
      <summary>{w("check.obligation_pages", { total, count: result.count })}</summary>
      <div className="av-stack">
        {result.count > result.fixes.length && <p>{w("check.pages_first", { shown: result.fixes.length, total })}</p>}
        <ul className="rp-pages" aria-label={w("check.pages_label")}>
          {result.fixes.map((fix) => (
            <li key={fix.item}><Link className="av-text-link rp-pages__link" to={fixPath(fix, caseId)!}>{w("check.page", { page: fix.item })}</Link></li>
          ))}
        </ul>
      </div>
    </details>
  );
}

function Failed({ caseId, result, size, declarations, lead = w("check.failed_title") }: { caseId: string; result: Result; size: number; declarations: Schemas["CasePack"]["declarations"]; lead?: string }) {
  const nameOf = useResultName();
  const locale = useLocale();
  const fix = result.fixes[0] ?? result.fix;
  // with a code, its one place is not a page: the sort to wait for, or the issues to confirm again
  const pages = result.key === "obligations_read" && !result.code;
  // The server counts the places to go, and one page can be two of them (read it, type it in). The reading screen
  // counts pages, so this card does too (FR-05).
  const left = result.unit === "page" && result.total != null && result.checked != null ? Math.max(0, result.total - result.checked) : 0;
  const to = fix ? fixPath(fix, caseId) : null;
  return (
    <li aria-label={nameOf(result)}>
      <Callout title={<Titled lead={lead} name={nameOf(result)} />} icon={<AlertIcon />} actions={to ? <LinkButton variant="secondary" to={to}>{fixLabel(fix)}</LinkButton> : undefined}>
        {explanation(result, size) && <p>{explanation(result, size)}</p>}
        {result.unit === "entry" && !!result.total && <p>{counted(result, locale)}</p>}
        {left > 0 && <p>{w("check.pages_left", { read: result.checked!.toLocaleString(locale), total: result.total!.toLocaleString(locale), left: left.toLocaleString(locale) })}</p>}
        {pages ? <PagesToRead caseId={caseId} result={result} /> : left === 0 && result.count > 1 && <p>{w("check.count", { count: result.count })}</p>}
        {result.key === "declaration_acknowledged" && <Acknowledge caseId={caseId} declarations={declarations} />}
      </Callout>
    </li>
  );
}

function Warnings({ caseId, warnings }: { caseId: string; warnings: Schemas["Warning"][] }) {
  const nameOf = useSectionName();
  // Your report numbers paragraphs within each section, so a warning does too (A-13).
  const found = useResource(() => unwrap(api.GET("/v1/cases/{case_id}/report/paragraphs", { params: { path: { case_id: caseId } } })), [caseId]);
  const placed = (warning: Schemas["Warning"]) => {
    const inSection = (found.data?.paragraphs ?? []).filter((p) => p.section === warning.section);
    const at = inSection.findIndex((p) => p.para_no === warning.para_no);
    return at < 0 ? warning.para_no : at + 1;
  };
  const { pack } = useCaseFrame();
  return (
    <section className="av-card av-stack" aria-labelledby="warn-title">
      <SectionIcon glyph="flag" tone="amber" />
      <h3 id="warn-title">{w("check.warnings")}</h3>
      <p className="av-muted">{w("check.warnings_intro")}</p>
      <ul className="av-report-list">
        {warnings.map((warning) => {
          const known = (WARNING_TYPES as readonly string[]).includes(warning.type);
          return (
            <li key={`${warning.paragraph_id}-${warning.type}-${warning.words}`} className="av-report-item">
              <p><strong>{known ? w(`check.warning.${warning.type as (typeof WARNING_TYPES)[number]}`) : kindWord(pack, warning.type)}</strong></p>
              <p className="av-muted">{w("check.warning.where", { section: nameOf(warning.section), para: placed(warning) })}</p>
              <p className="av-report-words">{warning.words}</p>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function SpotCheck({ caseId }: { caseId: string }) {
  const locale = useLocale();
  const list = useResource(() => unwrap(api.GET("/v1/cases/{case_id}/spot-checks", { params: { path: { case_id: caseId } } })), [caseId], { cache: "report/FinalCheck#SpotCheck:list" });
  const [email, setEmail] = useState("");
  const [started, setStarted] = useState<Schemas["SpotCheckStarted"] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [action, setAction] = useState<ErrorAction | null>(null);
  const send = async () => {
    setError(null);
    setAction(null);
    try {
      setStarted(await unwrap(api.POST("/v1/cases/{case_id}/spot-checks", { params: { path: { case_id: caseId } }, body: { reviewer_email: email } })));
      setEmail("");
      list.reload();
    } catch (err) {
      setError(errorMessage(err));
      setAction(errorAction(err, caseId));
    }
  };
  return (
    <section id="spot-check" className="av-card av-stack" aria-labelledby="spot-title">
      <SectionIcon glyph="shieldCheck" />
      <h3 id="spot-title">{w("check.spot")}</h3>
      <p>{w("check.spot_intro")}</p>
      {error && <Notice tone="error"><p>{error}</p>{action && <LinkButton to={action.to}>{action.label}</LinkButton>}</Notice>}
      {started && (
        <Notice tone="mint">
          <p>{w("check.spot_sent")}</p>
          <p className="av-report-mono">{w("check.spot_link", { path: `${window.location.origin}/spot-check/${started.token}` })}</p>
          <p>{w("check.spot_once", { date: longDate(started.expires_at, locale) })}</p>
        </Notice>
      )}
      <TextField label={w("check.spot_email")} name="reviewer_email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} />
      <div className="av-row">
        <Button variant="secondary" disabled={!email.includes("@")} onClick={() => send()}>{w("check.spot_send")}</Button>
      </div>
      {(list.data?.spot_checks.length ?? 0) > 0 && (
        <>
          <h4>{w("check.spot_list")}</h4>
          <ul className="av-report-list">
            {list.data!.spot_checks.map((s) => (
              <li key={s.id} className="av-report-item">
                <SpotRow spot={s} />
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}

function SpotRow({ spot }: { spot: Schemas["SpotCheckOut"] }) {
  if (spot.locked) return <p>{w("check.spot_locked", { email: spot.reviewer_email })}</p>;
  if (spot.responses.length === 0) return <p>{w("check.spot_waiting", { email: spot.reviewer_email })}</p>;
  const agree = spot.agree_count;
  return (
    <>
      <p>{w("check.spot_answered", { email: spot.reviewer_email, agree, total: spot.total })}</p>
      {spot.responses.filter((r) => !r.agrees && r.reason).map((r) => (
        <p key={r.fact_id} className="av-muted">{w("check.spot_disagree", { reason: r.reason })}</p>
      ))}
    </>
  );
}
