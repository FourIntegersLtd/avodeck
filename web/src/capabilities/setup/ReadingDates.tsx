// The two cards of dates on "Issues in this case": the days the expert reads in full (decision 0048) and the optional
// date of the event. Neither has a button of its own: "Confirm issues" saves what was typed. Only the server checks them.
import { useRef, useState } from "react";
import { errorMessage } from "../../foundation/lib/errors";
import { api, ApiError, unwrap, type Schemas } from "../../foundation/platform-client";
import { Notice, TextField } from "../../foundation/ui";
import { CoreCount } from "./CoreCount";
import { sw } from "./words";

const refused = (err: unknown) => err instanceof ApiError && err.status === 422;

const DAY = 86_400_000;

/** How long the days are, both counted, in at most two plain units; nothing while they make no span. Only words for the
 * screen: whether the days can be used is the server's to say. */
function lengthOf(start: string, end: string): string | null {
  const from = new Date(start);
  const after = new Date(new Date(end).getTime() + DAY);
  if (!(after > from)) return null; // also when a day is missing
  let months = (after.getUTCFullYear() - from.getUTCFullYear()) * 12 + after.getUTCMonth() - from.getUTCMonth();
  if (after.getUTCDate() < from.getUTCDate()) months -= 1;
  const whole = new Date(from);
  whole.setUTCMonth(from.getUTCMonth() + months);
  if (whole.getUTCDate() !== from.getUTCDate()) whole.setUTCDate(0); // no such day in that month: its last day
  const units = { years: Math.floor(months / 12), months: months % 12, days: Math.max(0, Math.round((after.getTime() - whole.getTime()) / DAY)) };
  const said = (["years", "months", "days"] as const).filter((u) => units[u] > 0 && !(u === "days" && units.years > 0)).map((u) => sw(`issues.length_${u}`, { count: units[u] }));
  return said.length > 1 ? sw("issues.length_two", { first: said[0]!, second: said[1]! }) : said[0]!;
}

/** What is typed beside what is saved. A reload that brings a different saved value shows it; one that brings the same
 * leaves what is typed alone. */
function useTyped<T>(saved: T, same: (a: T, b: T) => boolean) {
  const [typed, setTyped] = useState(saved);
  const [seen, setSeen] = useState(saved);
  if (!same(saved, seen)) {
    setSeen(saved);
    setTyped(saved);
  }
  return { typed, setTyped, unsaved: !same(typed, saved) };
}

/** The two days as typed. `save` sends them when they changed and says whether the confirm may go on. */
export function useReadingDates(caseId: string, period: Schemas["FocusOut"]["period"]) {
  const { typed, setTyped: setDays, unsaved } = useTyped({ start: period?.start ?? "", end: period?.end ?? "" }, (a, b) => a.start === b.start && a.end === b.end);
  const [error, setError] = useState<string | null>(null);
  const form = useRef<HTMLFormElement>(null);
  const setTyped = (days: typeof typed) => {
    setError(null); // it was about the days before this change
    setDays(days);
  };
  const ask = (message: string, day: "start" | "end") => {
    setError(message);
    form.current?.querySelector<HTMLInputElement>(`input[name=period_${day}]`)?.focus();
    return false;
  };
  const save = async () => {
    setError(null);
    if (!unsaved) return true;
    if (!typed.start || !typed.end) return ask(sw("issues.dates_both"), typed.start ? "end" : "start");
    try {
      await unwrap(api.PUT("/v1/cases/{case_id}/focus/period", { params: { path: { case_id: caseId } }, body: typed }));
      return true;
    } catch (err) {
      // the server refuses two things: days in the wrong order, and a last day still to come
      if (refused(err)) return ask(sw(typed.start > typed.end ? "issues.dates_reversed" : "issues.dates_future"), "end");
      return ask(errorMessage(err), "start");
    }
  };
  return { typed, setTyped, unsaved, error, ask, save, form };
}

/** `busy` while Confirm is on its way: the days are then read only, not disabled, so a refusal can still move there. */
export function ReadingDates({ caseId, dates, fromEvent, busy }: { caseId: string; dates: ReturnType<typeof useReadingDates>; fromEvent: boolean; busy: boolean }) {
  const { typed, setTyped, error, form } = dates;
  const length = lengthOf(typed.start, typed.end);
  return (
    <form ref={form} noValidate aria-labelledby="setup-reading-dates" className="av-card av-stack" onSubmit={(e) => e.preventDefault()}>
      <h2 id="setup-reading-dates">{sw("issues.dates_title")}</h2>
      {fromEvent && (
        <Notice tone="warning">
          <p>{sw("issues.dates_from_event")}</p>
        </Notice>
      )}
      <p>{sw("issues.dates_lead")}</p>
      <ul>
        <li>{sw("issues.dates_inside")}</li>
        <li>{sw("issues.dates_undated")}</li>
        <li>{sw("issues.dates_kinds")}</li>
      </ul>
      <p>{sw("issues.dates_rest")}</p>
      {error && (
        <Notice tone="error">
          <p>{error}</p>
        </Notice>
      )}
      <div className="av-setup-two">
        <TextField label={sw("issues.dates_first")} name="period_start" type="date" readOnly={busy} value={typed.start} onChange={(e) => setTyped({ ...typed, start: e.currentTarget.value })} />
        <TextField label={sw("issues.dates_last")} name="period_end" type="date" readOnly={busy} value={typed.end} onChange={(e) => setTyped({ ...typed, end: e.currentTarget.value })} />
      </div>
      {length && <p>{sw("issues.dates_length", { length })}</p>}
      <CoreCount caseId={caseId} start={typed.start} end={typed.end} usable={length !== null && !error} />
    </form>
  );
}

/** The optional date of the event, kept as `useReadingDates` keeps the two days. */
export function useEventDate(caseId: string, saved: string) {
  const { typed, setTyped: setDay, unsaved } = useTyped(saved, Object.is);
  const [error, setError] = useState<string | null>(null);
  const setTyped = (day: string) => {
    setError(null);
    setDay(day);
  };
  const form = useRef<HTMLFormElement>(null);
  const save = async () => {
    setError(null);
    if (!unsaved) return true;
    try {
      await unwrap(api.PUT("/v1/cases/{case_id}/focus/index-date", { params: { path: { case_id: caseId } }, body: { index_date: typed || null } }));
      return true;
    } catch (err) {
      setError(refused(err) ? sw("issues.date_invalid") : errorMessage(err));
      form.current?.querySelector("input")?.focus();
      return false;
    }
  };
  return { typed, setTyped, unsaved, error, save, form };
}

/** When given, the records from the days around it are always shown. */
export function EventDate({ date, busy }: { date: ReturnType<typeof useEventDate>; busy: boolean }) {
  return (
    <form ref={date.form} className="av-card av-stack av-setup-eventdate" onSubmit={(e) => e.preventDefault()}>
      <TextField label={sw("issues.date_label")} hint={sw("issues.date_hint")} error={date.error ?? undefined} name="index_date" type="date" readOnly={busy} value={date.typed} onChange={(e) => date.setTyped(e.currentTarget.value)} />
    </form>
  );
}
