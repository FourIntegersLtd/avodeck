// Small helpers the five after-serving screens share: waiting for a queued job, dates, labels for pack keys, and a
// labelled select.
import { useEffect, useId, useRef, useState, type KeyboardEvent, type SelectHTMLAttributes } from "react";
import { useSearchParams } from "react-router-dom";
import { hasMessage, humanise, t } from "../../foundation/i18n";
import { DEFAULT_LOCALE, formatDay, formatList, parseDay } from "../../foundation/i18n/dates";
import { useCaseFrame } from "../../foundation/lib/caseFrame";
import { errorMessage } from "../../foundation/lib/errors";
import { screenPath } from "../../foundation/lib/screens";
import { useResource } from "../../foundation/lib/useResource";
import { api, ApiError, unwrap } from "../../foundation/platform-client";
import { LinkButton } from "../../foundation/ui";
import { w } from "./words";
import { useOnCaseChange } from "../../foundation/lib/sse";
import { useSession } from "../../foundation/lib/session";

export const versionTag = (version: number | string) => `"${version}"`;

const WAIT_LIMIT_MS = 120_000;

/** After queuing a job, reloads when the case's jobs change (over the live stream) until `signal` (for example
 * the newest version id) changes, and stops waiting after two minutes. */
export function useWaiting(reload: () => void, signal: unknown) {
  const { item } = useCaseFrame();
  const [from, setFrom] = useState<{ signal: unknown } | null>(null);
  useOnCaseChange(from ? item.id : null, reload);
  useEffect(() => {
    if (!from) return;
    const timer = window.setTimeout(() => setFrom(null), WAIT_LIMIT_MS); // clock, not data
    return () => window.clearTimeout(timer);
  }, [from]);
  useEffect(() => {
    if (from && signal !== from.signal) setFrom(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signal]);
  return { waiting: from !== null, start: () => setFrom({ signal }) };
}

export function useLocale(): string {
  return useSession().me.person.locale || DEFAULT_LOCALE;
}

/** A calendar day (YYYY-MM-DD) or a moment, as "28 November 2026". Days are the court's own; they never shift. */
export const longDate = (value: string, locale: string): string => formatDay(value, locale, "long");

/** "28 Nov". */
export const shortDate = (value: string, locale: string): string => formatDay(value, locale, "short");

/** "14–16 Jun 2027": a run of days, or the one day when it starts and ends together. */
export function dateRange(from: string, to: string, locale: string): string {
  try {
    const f = new Intl.DateTimeFormat(locale, { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
    if (from === to) return f.format(parseDay(from));
    const a = f.formatToParts(parseDay(from));
    const b = f.formatToParts(parseDay(to));
    const part = (parts: Intl.DateTimeFormatPart[], type: string) => parts.find((p) => p.type === type)?.value ?? "";
    if (part(a, "month") === part(b, "month") && part(a, "year") === part(b, "year")) {
      return a.map((p) => (p.type === "day" ? `${part(a, "day")}–${part(b, "day")}` : p.value)).join("");
    }
    return `${f.format(parseDay(from))} – ${f.format(parseDay(to))}`;
  } catch {
    return `${from} – ${to}`;
  }
}

/** "Saturday 19 December". */
export const weekdayDate = (value: string, locale: string): string => formatDay(value, locale, "weekday");

/** "1 December": the day and month without the year. */
export const dayMonth = (value: string, locale: string): string => formatDay(value, locale, "dayMonth");

/** The words for a pack key under `after_serving.<group>.`, else the key in plain words. */
export function keyName(group: string, key: string): string {
  const full = `after_serving.${group}.${key}`;
  return hasMessage(full) ? t(full) : humanise(key);
}

export const capitalise = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

/** The pack's paragraphs of declaration wording, one entry per paragraph. */
export function declarationParts(declarations: Array<{ key?: string; text?: string | null }>): string[] {
  return declarations.flatMap((d) => (d.text ?? "").split("\n\n").filter(Boolean));
}

export function Select({ label, children, ...rest }: { label: string } & SelectHTMLAttributes<HTMLSelectElement>) {
  const id = useId();
  return (
    <div className="av-field">
      <label className="av-field__label" htmlFor={id}>{label}</label>
      <select id={id} className="av-input" {...rest}>{children}</select>
    </div>
  );
}

/** For a form opened by a button: scrolls it into view with the cursor in its first box, and Escape closes it.
 * Without `onClose` (a form that is always there) it does neither. */
export function useOpenedForm<T extends HTMLElement>(onClose?: () => void) {
  const ref = useRef<T>(null);
  const opened = useRef(!!onClose);
  useEffect(() => {
    if (!opened.current) return;
    ref.current?.scrollIntoView?.({ block: "nearest" });
    ref.current?.querySelector<HTMLElement>("input, select, textarea")?.focus({ preventScroll: true });
  }, []);
  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key === "Escape") onClose?.();
  };
  return { ref, onKeyDown };
}

/** Where a set of questions or the other expert's report comes from: add the file to the case, or pick one
 * already added (kept in the address as `?document=`). */
export function ChooseFile({ caseId }: { caseId: string }) {
  const [params, setParams] = useSearchParams();
  const summary = useResource(() => unwrap(api.GET("/v1/cases/{case_id}/bundle/summary", { params: { path: { case_id: caseId } } })), [caseId]);
  const add = screenPath("add_papers", { caseId });
  const documents = summary.data?.documents ?? [];
  return (
    <div className="av-stack">
      {add && <div><LinkButton to={add} variant="secondary">{w("files.add")}</LinkButton></div>}
      {documents.length > 0 && (
        <Select label={w("files.which")} value={params.get("document") ?? ""} onChange={(e) => setParams({ document: e.target.value }, { replace: true })}>
          <option value="" />
          {documents.map((d) => <option key={d.id} value={d.id}>{d.filename}</option>)}
        </Select>
      )}
    </div>
  );
}

const PAGE_REASONS = {
  processing_incomplete: "sign.refused.processing_incomplete",
  failed_page_cited: "sign.refused.failed_page_cited",
  region_undecided: "sign.refused.region_undecided",
  open_conflict: "sign.refused.open_conflict",
  open_duplicate: "sign.refused.open_duplicate",
  open_incomplete: "sign.refused.open_incomplete",
  late_facts_unacknowledged: "sign.refused.late_facts_unacknowledged",
} as const;
type PageRefusal = { code: keyof typeof PAGE_REASONS; pages: number[] };

// These can need the citation taken out, which neither screen can do to a saved change or answer.
const MAY_NEED_HELP = new Set<string>(["failed_page_cited", "open_conflict"]);

/** The lines to show when signing is refused: for `not_signable`, which pages and what to do about each. */
export function signRefusal(error: unknown, errors: Record<string, string>, locale: string): string[] {
  if (!(error instanceof ApiError) || error.code !== "not_signable") {
    const said = errorMessage(error, errors);
    return error instanceof ApiError && error.code === "citation_problems" ? [said, w("sign.refused.help")] : [said];
  }
  const found = (Array.isArray(error.extra.open) ? (error.extra.open as PageRefusal[]) : [])
    .filter((i) => i.code in PAGE_REASONS && i.pages.length > 0);
  const why = found.map((i) => w(PAGE_REASONS[i.code], { count: i.pages.length, pages: formatList(i.pages, locale) }));
  const help = found.some((i) => MAY_NEED_HELP.has(i.code)) ? [w("sign.refused.help")] : [];
  return [w("sign.refused"), ...(why.length ? why : [w("sign.refused.pages")]), ...help];
}
