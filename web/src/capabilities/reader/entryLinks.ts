// The links of the reading order (decision 0048): to an entry's page, to the check of the entries with no link found, to
// page order, and to the entry the server names next. The order itself is the server's; nothing here sorts.
import { api, unwrap, type Schemas } from "../../foundation/platform-client";
import { foundWords } from "./Why";
import type { WordKey } from "./words";

type Entry = Schemas["PileEntry"];

/** Sent with a link to `/read` to open it in page order when the case starts on the reading order. */
export const PAGE_ORDER = { order: "pages" } as const;

/** The address of an entry's page: the entry (so the page reads it), the matched word ids and the ids of the terms that
 * found them. The page names the terms itself from the expert's list: no word of theirs goes in the address. An entry
 * none of their words found carries the words another search pointed at (sent only once the page was read). */
export function pageLink(
  caseId: string,
  entry: { id: string; first_page: number; matched?: Entry["matched"]; raises?: Entry["raises"] },
): string {
  const query = new URLSearchParams({ entry: entry.id });
  const ids = foundWords(entry);
  if (ids.length) query.set("match", ids.join(","));
  const termIds = [...new Set((entry.matched ?? []).map((m) => m.term_id))];
  if (termIds.length) query.set("term_id", termIds.join(","));
  return `/cases/${caseId}/read/${entry.first_page}?${query.toString()}`;
}

/** The address of one part of the check. */
export const checkLink = (caseId: string, from: number) => `/cases/${caseId}/read/piles?pile=none${from > 0 ? `&from=${from}` : ""}`;

/** Sent with a link from the check to an entry's page, so the page can lead back to that part of the check. */
export const fromCheck = (from: number) => ({ check: from });

/** The part of the check a page was opened from, or null when it was opened from anywhere else. */
export const checkPart = (state: unknown) =>
  typeof state === "object" && state !== null && "check" in state && typeof state.check === "number" ? state.check : null;

/** What to say when the records are in no order yet. With one of the other statuses there is an order. */
export const NOT_IN_ORDER: Partial<Record<Schemas["PileList"]["status"], WordKey>> = {
  none: "piles.not_chosen",
  idle: "piles.not_started",
  scoring: "piles.scoring",
  failed: "piles.failed",
};

/** `GET /cases/{case_id}/entries/next`. Written by hand until the client is regenerated; then use `api.GET` as it is. */
interface NextEntryOut {
  status: Schemas["PileList"]["status"];
  entry: Entry | null;
}
type GetNext = (
  path: "/v1/cases/{case_id}/entries/next",
  init: { params: { path: { case_id: string }; query: { after?: string } } },
) => Promise<{ data?: NextEntryOut; error?: unknown; response: Response }>;

/** Where to go on from the entry opened (from the start with none), or what to say when there is nowhere to go. That
 * every entry is read is said only when the server has an order and finds none unread in it. */
export async function nextEntry(caseId: string, after?: string): Promise<{ to: string } | { say: WordKey; ordered: boolean }> {
  const query = after === undefined ? {} : { after };
  const next = await unwrap((api.GET as unknown as GetNext)("/v1/cases/{case_id}/entries/next", { params: { path: { case_id: caseId }, query } }));
  const notReady = NOT_IN_ORDER[next.status];
  if (notReady) return { say: notReady, ordered: false };
  if (!next.entry) return { say: "piles.all_read", ordered: true };
  return next.entry.id === after ? { say: "piles.only_left", ordered: true } : { to: pageLink(caseId, next.entry) };
}
