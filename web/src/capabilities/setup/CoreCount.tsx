// How many entries the typed dates mean reading in full, before Confirm (FR-17). The server counts and says why; this
// only shows the numbers. Nothing is shown while it counts, and Confirm never waits for it.
import { useEffect, useState } from "react";
import { formatList, formatNumber } from "../../foundation/i18n/dates";
import { useOnCaseChange } from "../../foundation/lib/sse";
import { useResource } from "../../foundation/lib/useResource";
import { api, unwrap } from "../../foundation/platform-client";
import { sw } from "./words";

/** `GET /cases/{case_id}/focus/core-count`. Written by hand until the client is regenerated; then use `Schemas`. */
export interface CoreCountOut {
  total: number;
  period: number;
  undated: number;
  kind: number;
  source: number;
  pages_not_listed: number;
  all_found: boolean;
}
type GetCount = (
  path: "/v1/cases/{case_id}/focus/core-count",
  init: { params: { path: { case_id: string }; query: { start: string; end: string } } },
) => Promise<{ data?: CoreCountOut; error?: unknown; response: Response }>;

const TYPING_MS = 400;

/** Asks once the days have stopped changing, and only while `usable`; the days the screen opens with, at once. */
export function CoreCount({ caseId, start, end, usable }: { caseId: string; start: string; end: string; usable: boolean }) {
  const days = `${start} ${end}`;
  const [settled, setSettled] = useState(days);
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(days), TYPING_MS); // clock, not data: a pause after typing
    return () => window.clearTimeout(timer);
  }, [days]);
  return (
    <div aria-live="polite" className="av-stack">
      {usable && settled === days && <Counted key={days} caseId={caseId} start={start} end={end} />}
    </div>
  );
}

function Counted({ caseId, start, end }: { caseId: string; start: string; end: string }) {
  const { data, error, reload } = useResource(
    () => unwrap((api.GET as unknown as GetCount)("/v1/cases/{case_id}/focus/core-count", { params: { path: { case_id: caseId }, query: { start, end } } })),
    [caseId, start, end],
  );
  useOnCaseChange(caseId, reload); // also once all are found: a corrected date or a page read again changes the number
  // the days are both given and in order here, so the one thing the server can refuse is a last day still to come
  if (error) return <p>{sw(error.status === 422 ? "issues.dates_future" : "issues.count_failed")}</p>;
  if (!data) return null;
  const n = (count: number) => formatNumber(count, null);
  const why = (["period", "undated", "kind", "source"] as const).filter((reason) => data[reason] > 0).map((reason) => sw(`issues.count_${reason}`, { n: n(data[reason]) }));
  const notYet = data.total === 0 && !data.all_found;
  return (
    <>
      {data.total > 0 && <p>{sw("issues.count", { count: data.total, total: n(data.total), why: formatList(why, null) })}</p>}
      {data.total === 0 && <p>{sw(notYet ? "issues.count_not_yet" : "issues.count_none")}</p>}
      {data.pages_not_listed > 0 && <p>{sw("issues.count_pages", { count: data.pages_not_listed, total: n(data.pages_not_listed) })}</p>}
      {!data.all_found && !notYet && <p>{sw("issues.count_growing")}</p>}
    </>
  );
}
