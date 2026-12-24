// The two cards of dates on "Issues in this case": the days the expert reads in full (decision 0048) and the optional
// date of the event. Neither has a button of its own: "Confirm issues" saves what was typed. Only the server checks them.
import { useRef, useState } from "react";
import { errorMessage } from "../../foundation/lib/errors";
import { api, ApiError, unwrap, type Schemas } from "../../foundation/platform-client";
import { Notice, TextField } from "../../foundation/ui";
import { sw } from "./words";

const refused = (err: unknown) => err instanceof ApiError && err.status === 422;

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
  const { typed, setTyped, unsaved } = useTyped({ start: period?.start ?? "", end: period?.end ?? "" }, (a, b) => a.start === b.start && a.end === b.end);
  const [error, setError] = useState<string | null>(null);
  const form = useRef<HTMLFormElement>(null);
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

export function ReadingDates({ dates, fromEvent }: { dates: ReturnType<typeof useReadingDates>; fromEvent: boolean }) {
  const { typed, setTyped, error, form } = dates;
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
        <TextField label={sw("issues.dates_first")} name="period_start" type="date" value={typed.start} onChange={(e) => setTyped({ ...typed, start: e.currentTarget.value })} />
        <TextField label={sw("issues.dates_last")} name="period_end" type="date" value={typed.end} onChange={(e) => setTyped({ ...typed, end: e.currentTarget.value })} />
      </div>
    </form>
  );
}

/** The optional date of the event, kept as `useReadingDates` keeps the two days. */
export function useEventDate(caseId: string, saved: string) {
  const { typed, setTyped, unsaved } = useTyped(saved, Object.is);
  const [error, setError] = useState<string | null>(null);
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
export function EventDate({ date }: { date: ReturnType<typeof useEventDate> }) {
  return (
    <form ref={date.form} className="av-card av-stack av-setup-eventdate" onSubmit={(e) => e.preventDefault()}>
      <TextField label={sw("issues.date_label")} hint={sw("issues.date_hint")} error={date.error ?? undefined} name="index_date" type="date" value={date.typed} onChange={(e) => date.setTyped(e.currentTarget.value)} />
    </form>
  );
}
