import { useEffect, useId, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { humanise, t } from "../i18n";
import { firstScreenInCase, screenPath } from "../lib/screens";
import { cx } from "./cx";
import { initials } from "./initials";
import { Logo } from "./Logo";

export interface CaseHeaderProps {
  /** The case's workflow steps, from its pack (`GET /v1/cases/{id}/pack`). */
  steps: Array<{ key: string; screens?: string[] }>;
  current?: string | null;
  /** The route's screen key: marked in the row of the current step's screens. */
  screen?: string;
  title?: ReactNode;
  children?: ReactNode;
  /** Set to draw the case's one bar: logo, case name and details, step links and the avatar. */
  bar?: boolean;
  caseId?: string;
  /** Under the case name: "case type · due 30 Nov". */
  subtitle?: ReactNode;
  /** Whole-number percent done for the steps that can say (by step key), shown on the step's pill. */
  progress?: Record<string, { done: number; total: number; percent: number; finished?: boolean }>;
  /** False until a report has been served: the court step then offers only its landing screen (and closing). */
  served?: boolean;
  /** Screen keys with nothing to show for this case: no tab, and no step pill leads to them. */
  hidden?: string[];
  /** Screen keys listed from every step, after the current step's own screens. */
  always?: string[];
  /** Screen names the case's pack words itself (`vocabulary`), by screen key. */
  screenWords?: Record<string, string>;
  /** The signed-in person's name, for the initials. */
  person?: string | null;
  /** Actions capabilities registered for this case (foundation/lib/slots), already filtered. */
  actions?: Array<{ key: string; labelKey: string; to: string }>;
}

/** The step's name: a slice or language file may name it, otherwise the pack key is shown. */
export function stepLabel(key: string): string {
  return t(`steps.${key}`, {}, humanise(key));
}

/** Where a step pill goes: the first of the step's screens that a slice has registered. */
function stepPath(
  step: { screens?: string[] },
  caseId: string | undefined,
): string | null {
  if (!caseId) return null;
  return firstScreenInCase(step.screens, caseId);
}

/**
 * A step is ticked only when the server says it is finished; without that word, when its own count is
 * complete. A step with nothing to count is never done.
 */
export function stepFinished(
  counted: { done: number | null; total: number | null; finished?: boolean } | undefined,
): boolean {
  if (counted?.finished !== undefined) return counted.finished;
  return !!counted && counted.total !== null && counted.total > 0 && (counted.done ?? 0) >= counted.total;
}

/**
 * The case's steps as pills: done steps show a tick, the current step is marked. With `bar` this is the
 * single bar at the top of every case screen; without it, just the title and the pills.
 */
// Big counts read as a percentage, small ones as "x of y".
const PERCENT_FROM = 20;
function stepProgressText({
  done,
  total,
  percent,
}: {
  done: number;
  total: number;
  percent: number;
}) {
  return total >= PERCENT_FROM
    ? t("ui.case_header.progress", { percent })
    : t("ui.case_header.progress_count", { done, total });
}

// Screens of the court stage that have nothing to act on until a report is served; the landing screen says so.
const AFTER_SERVING_ONLY = [
  "court_orders",
  "written_questions",
  "new_material",
  "correct_report",
  "expert_meeting",
  "court_bundle_pages",
  "trial_pack",
  "witness_box",
];

/** The current step's screens a click can reach: registered inside this case and needing no id. */
export function stepScreens(
  step: { screens?: string[] } | undefined,
  caseId: string | undefined,
  hidden: string[] = [],
): Array<{ key: string; to: string }> {
  if (!step || !caseId) return [];
  const seen = new Set<string>();
  const found: Array<{ key: string; to: string }> = [];
  for (const key of step.screens ?? []) {
    if (hidden.includes(key)) continue;
    const to = screenPath(key, { caseId });
    if (
      !to ||
      !to.startsWith(`/cases/${caseId}/`) ||
      to.endsWith("/") ||
      seen.has(to)
    )
      continue;
    seen.add(to);
    found.push({ key, to });
  }
  return found;
}

/** A screen's name in the row: the pack's word, else a slice's or the language file's, else the key in plain form. */
export function screenLabel(key: string, words: Record<string, string> = {}): string {
  const word = words[key];
  return word ? word.charAt(0).toUpperCase() + word.slice(1) : t(`screens.${key}`, {}, humanise(key));
}

// Below this the bar, the step pills and the screen tabs would take most of the window.
const NARROW = "(max-width: 960px)";

function useNarrowWindow(): boolean {
  return useSyncExternalStore(
    (changed) => {
      const query = window.matchMedia?.(NARROW);
      query?.addEventListener("change", changed);
      return () => query?.removeEventListener("change", changed);
    },
    () => window.matchMedia?.(NARROW).matches ?? false,
  );
}

export function CaseHeader({
  steps,
  current,
  screen,
  title,
  children,
  bar,
  caseId,
  subtitle,
  person,
  progress,
  actions,
  served,
  hidden = [],
  always = [],
  screenWords,
}: CaseHeaderProps) {
  // Inside the reader and on narrow windows the bar is one line: steps and tabs open from one button.
  const narrow = useNarrowWindow();
  const compact = !!bar && (narrow || screen === "reader");
  const [openFor, setOpenFor] = useState<string | null>(null);
  const place = `${current ?? ""}|${screen ?? ""}`;
  const open = openFor === place;
  const stepsButton = useRef<HTMLButtonElement>(null);
  const panelId = useId();
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      setOpenFor(null);
      stepsButton.current?.focus();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open]);
  const currentIndex = steps.findIndex((s) => s.key === current);
  const pills =
    steps.length === 0 ? null : (
      <nav
        aria-label={t("ui.case_header.steps")}
        className="av-case-bar__steps"
      >
        <ol className="av-steps">
          {steps.map((step, i) => {
            // A tick means the step is finished, never only that it comes before this one.
            const counted = progress?.[step.key];
            const finished = stepFinished(counted);
            const state = i === currentIndex ? "current" : finished ? "done" : "todo";
            const to = bar ? stepPath(step, caseId) : null;
            const inner = (
              <span className="av-step__pill">
                {state === "done" ? (
                  <svg
                    className="av-step__tick"
                    width="16"
                    height="16"
                    viewBox="0 0 24 24"
                    aria-hidden="true"
                    focusable="false"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="3"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  >
                    <path d="M5 12l5 5 9-10" />
                  </svg>
                ) : (
                  <span className="av-step__marker">{String(i + 1)}</span>
                )}
                {stepLabel(step.key)}
                {progress?.[step.key] && (
                  <span className="av-step__pct">
                    {stepProgressText(progress[step.key]!)}
                  </span>
                )}
              </span>
            );
            return (
              <li
                key={step.key}
                className={`av-step av-step--${state}`}
                aria-current={state === "current" ? "step" : undefined}
              >
                {to ? (
                  <Link className="av-step__hit" to={to}>
                    {inner}
                  </Link>
                ) : (
                  <span className="av-step__hit">{inner}</span>
                )}
              </li>
            );
          })}
        </ol>
      </nav>
    );
  const notYet = served === false ? [...hidden, ...AFTER_SERVING_ONLY] : hidden;
  const own = bar ? stepScreens(steps[currentIndex], caseId, notYet) : [];
  const kept = bar && currentIndex >= 0 ? stepScreens({ screens: always }, caseId, own.map((x) => x.key)) : [];
  const here = [...own, ...kept];
  const row =
    here.length < 2 && !here.some((x) => always.includes(x.key)) ? null : (
      <nav
        aria-label={t(kept.length > 0 ? "ui.case_header.screens_case" : "ui.case_header.screens")}
        className="av-case-bar__screens"
      >
        <ul>
          {here.map((x) => (
            <li key={x.key}>
              <Link
                to={x.to}
                aria-current={x.key === screen ? "page" : undefined}
                aria-label={t("ui.case_header.screen_link", { screen: screenLabel(x.key, screenWords) })}
              >
                {screenLabel(x.key, screenWords)}
              </Link>
            </li>
          ))}
        </ul>
      </nav>
    );
  // The rest of the app, which the case bar would otherwise hide.
  const help = screenPath("help");
  const places = (
    <nav aria-label={t("ui.case_header.places")} className="av-case-bar__places">
      <ul>
        <li><Link className="av-text-link" to="/today">{t("app.nav.today")}</Link></li>
        <li><Link className="av-text-link" to="/messages">{t("app.nav.messages")}</Link></li>
        {help && <li><Link className="av-text-link" to={help}>{t("app.nav.help")}</Link></li>}
      </ul>
    </nav>
  );
  if (!bar) {
    return (
      <div className="av-case-header">
        {title}
        {pills}
        {children}
      </div>
    );
  }
  return (
    <>
      <header className={cx("av-case-bar", compact && "av-case-bar--compact")}>
        {!compact && (
          <>
            <span className="av-case-bar__home">
              <Logo />
            </span>
            <span className="av-case-bar__divider" aria-hidden="true" />
          </>
        )}
        <Link to={screenPath("cases") ?? "/today"} className="av-text-link av-case-bar__back">
          {t("ui.case_header.cases")}
        </Link>
        <div className="av-case-bar__name">
          {title}
          {!compact && subtitle && <span className="av-case-bar__sub">{subtitle}</span>}
        </div>
        {!compact && pills}
        {compact && (
          <button ref={stepsButton} type="button" className="av-case-bar__toggle" aria-expanded={open} aria-controls={panelId} onClick={() => setOpenFor(open ? null : place)}>
            {t("ui.case_header.steps_toggle")}
          </button>
        )}
        {!compact && places}
        {actions && actions.length > 0 && caseId ? (
          <AvatarMenu person={person} settingsTo={`/cases/${caseId}/team`} />
        ) : (
          <Link to="/account" className="av-shell__avatar">
            <span className="av-shell__avatar-disc" aria-hidden="true">
              {initials(person)}
            </span>
            <span className="av-visually-hidden">{t("app.nav.account")}</span>
          </Link>
        )}
        {children}
      </header>
      {!compact && row}
      {compact && open && (
        <div id={panelId} className="av-case-bar__panel" onClick={(e) => (e.target as Element).closest("a") && setOpenFor(null)}>
          {pills}
          {row}
          {places}
        </div>
      )}
    </>
  );
}

/** The avatar as a disclosure button: "Your account", and "Case settings" when the case has any action to show. */
function AvatarMenu({
  person,
  settingsTo,
}: {
  person?: string | null;
  settingsTo: string;
}) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const panelId = useId();
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      setOpen(false);
      button.current?.focus();
    };
    const onDown = (e: MouseEvent) => {
      if (root.current && !root.current.contains(e.target as Node))
        setOpen(false);
    };
    document.addEventListener("keydown", onKey);
    document.addEventListener("mousedown", onDown);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("mousedown", onDown);
    };
  }, [open]);
  return (
    <div className="av-avatar-menu" ref={root}>
      <button
        ref={button}
        type="button"
        className="av-shell__avatar"
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen((o) => !o)}
      >
        <span className="av-shell__avatar-disc" aria-hidden="true">
          {initials(person)}
        </span>
        <span className="av-visually-hidden">
          {t("ui.case_header.account")}
        </span>
      </button>
      {open && (
        <ul id={panelId} className="av-avatar-menu__panel" role="list">
          <li>
            <Link to="/account" onClick={() => setOpen(false)}>
              {t("ui.case_header.account")}
            </Link>
          </li>
          <li>
            <Link to={settingsTo} onClick={() => setOpen(false)}>
              {t("ui.case_header.settings")}
            </Link>
          </li>
        </ul>
      )}
    </div>
  );
}
