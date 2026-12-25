// Parts shared by slice D's screens: labelled boxes, dates and the status badge for a fact.
import { createContext, useContext, useId, type ReactNode, type TextareaHTMLAttributes } from "react";
import { useParams } from "react-router-dom";
import { humanise } from "../../foundation/i18n";
import { useResource } from "../../foundation/lib/useResource";
import { kindWord as packKindWord } from "../../foundation/lib/packWords";
import { api, unwrap, type Schemas } from "../../foundation/platform-client";
import { Notice } from "../../foundation/ui";
import type { Status } from "../../foundation/ui/StatusBadge";
import { w } from "./words";
import { formatDay } from "../../foundation/i18n/dates";

export const casePath = (caseId: string) => ({ params: { path: { case_id: caseId } } });

/** "2024-05-15" -> "15 May 2024" (a calendar date, never shifted by timezone). */
export function longDate(iso: string | null | undefined): string {
  if (!iso) return w("common.no_date");
  return formatDay(iso.slice(0, 10), undefined, "long");
}

/** A fact's status in glossary terms: edited counts as checked by the expert. */
export const statusOf = (status: string): Status => (status === "verified" || status === "edited" ? "checked" : "please_check");

/** The pack names fact kinds by key; with no words for one we show the key in plain letters. */
export const kindWord = (kind: string) => humanise(kind);

const PackContext = createContext<Schemas["CasePack"] | null>(null);
const MarkUncheckedContext = createContext(false);
const VERIFY_AT_CITE = "verify_at_cite";

/** Gives a screen the case's pack, so fact kinds show in the pack's own words (rule 11). */
export function PackScope({ children }: { children: ReactNode }) {
  const { caseId = "" } = useParams();
  const pack = useResource(() => unwrap(api.GET("/v1/cases/{case_id}/pack", casePath(caseId))), [caseId], { cache: "understand/shared#PackScope:pack" });
  // Flag `verify_at_cite`: findings are checked when they are cited, so the ones not checked yet are marked. Unreadable flags mean off.
  const flags = useResource(() => unwrap(api.GET("/v1/feature-flags")).then((r) => r.flags[VERIFY_AT_CITE] === true).catch(() => false), [], { cache: "understand/shared#PackScope:flags" });
  return (
    <PackContext.Provider value={pack.data ?? null}>
      <MarkUncheckedContext.Provider value={flags.data === true}>{children}</MarkUncheckedContext.Provider>
    </PackContext.Provider>
  );
}

/** The pack's word for a fact kind, else the plain-letters fallback while the pack loads. */
export function useKindWord(): (kind: string) => string {
  const pack = useContext(PackContext);
  return (kind) => packKindWord(pack, kind);
}

/** "We think this is a ..." in the pack's word for the kind; without the pack's word, no kind is named. */
export function usePageGuessWords(): (kind: string) => string {
  const pack = useContext(PackContext);
  return (kind) => {
    if (!pack) return w("availability.software_label");
    const word = packKindWord(pack, kind).toLowerCase();
    return w(/^[aeiou]/.test(word) ? "availability.software_label_an" : "availability.software_label_a", { kind: word });
  };
}

/** How many entries have no known arrival, naming the place they would reach in the pack's word for it. */
export function useArrivalUnknownWords(): (count: number) => string {
  const pack = useContext(PackContext);
  return (count) => {
    const practice = pack?.vocabulary.practice;
    return typeof practice === "string" && practice ? w("consultation.unknown_fold", { count, practice }) : w("consultation.unknown_fold_plain", { count });
  };
}

/** Whether to mark an entry "Not checked yet": the flag is on and the server says the entry is not checked (never worked out here). */
export function useNotChecked(): (entry: { checked?: boolean }) => boolean {
  const on = useContext(MarkUncheckedContext);
  return (entry) => on && entry.checked === false;
}

/** The note beside a date the software was not sure of. */
export function DateToCheck() {
  return <span className="av-understand-unchecked">{w("common.date_please_check")}</span>;
}

/** The visible mark for an entry the expert has not checked yet. */
export function NotCheckedTag() {
  return <span className="av-understand-unchecked">{w("common.not_checked_yet")}</span>;
}

/** "2024-05-15" -> "15 May" (the year is left out; the screens that use it sit inside one record). */
export const shortDay = (iso: string | null | undefined): string => (iso ? formatDay(iso.slice(0, 10), undefined, "short") : w("common.no_date"));

export const pageLabel = (page: number) => w("common.page", { page });

type DatedEvent = { fact_id: string; page_no: number; event_date?: string | null; available_at?: string | null };

/** Date used to place a dot on the timeline (event day, else when the record became available). */
export function axisIso(e: DatedEvent): string | null {
  return e.event_date ?? e.available_at ?? null;
}

/** Consultation needs a visit day; undated entries open Read on the cited page. */
export function entryHref(caseId: string, event: DatedEvent): string {
  if (axisIso(event)) return `/cases/${caseId}/consultation/${event.fact_id}`;
  return `/cases/${caseId}/read/${event.page_no}?fact=${event.fact_id}`;
}

export function TextArea({ label, hint, ...box }: { label: string; hint?: string } & Omit<TextareaHTMLAttributes<HTMLTextAreaElement>, "id">) {
  const id = useId();
  return (
    <div className="av-field">
      <label className="av-field__label" htmlFor={id}>
        {label}
      </label>
      {hint && (
        <p className="av-field__hint" id={`${id}-hint`}>
          {hint}
        </p>
      )}
      <textarea id={id} className="av-textarea av-understand-textarea" aria-describedby={hint ? `${id}-hint` : undefined} {...box} />
    </div>
  );
}

/** What the signed-in person may do on this case (Case.allowed_actions). Buttons follow it; the server still checks. */
export function useCan(caseId: string): (action: string) => boolean {
  const found = useResource(() => unwrap(api.GET("/v1/cases/{case_id}", casePath(caseId))), [caseId], { cache: "understand/shared#useCan:found" });
  const actions = found.data?.allowed_actions ?? [];
  return (action: string) => actions.includes(action);
}

/** Shown when guidance the case was first shown has changed in the pack since (codes only). */
export function GuidanceChanged({ codes }: { codes: string[] | undefined }) {
  if (!codes || codes.length === 0) return null;
  return (
    <Notice>
      <p>{w("common.guidance_changed", { codes: codes.join(", ") })}</p>
    </Notice>
  );
}
