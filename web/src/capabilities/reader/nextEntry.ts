// Which entry comes next in the reading order (decision 0048), as the list shows it: those to read in full, then each
// group in turn, and in a group those a search raised before the rest. The server sorts and says what is read; this only
// finds the next one. Asked only from the list or once the opened entry is read, so nothing comes early (rule 3).
import { api, unwrap, type Schemas } from "../../foundation/platform-client";
import { foundWords, GROUPS, listQuery, type ListKey } from "./Why";

type Entry = Schemas["PileEntry"];

export const LIST_LIMIT = 500; // the most the server gives at once, so the entries to read in full are together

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

/** Every entry of one list, in the order it is shown. One to read in full is only in its own list here. */
async function wholeList(caseId: string, list: ListKey): Promise<Entry[]> {
  const all: Entry[] = [];
  let cursor: number | null = null;
  do {
    const query = { ...listQuery(list), ...(cursor === null ? {} : { cursor }), limit: LIST_LIMIT };
    const part: Schemas["PileList"] = await unwrap(api.GET("/v1/cases/{case_id}/entries", { params: { path: { case_id: caseId }, query } }));
    all.push(...part.entries);
    cursor = part.next_cursor;
  } while (cursor !== null);
  if (list === "core") return all;
  const own = all.filter((e) => !e.core);
  return [...own.filter((e) => e.routes.length > 0), ...own.filter((e) => e.routes.length === 0)];
}

/** The next unread entry after the one opened (the first of all when none is): the rest of its list, then the other
 * lists in order, then what was passed over earlier in its list. Null when every entry is read. */
export async function nextEntry(caseId: string, opened: Entry | null): Promise<Entry | null> {
  const own: ListKey = !opened || opened.core ? "core" : opened.band;
  const list = await wholeList(caseId, own);
  const at = opened ? list.findIndex((e) => e.id === opened.id) : -1;
  const unread = (entries: Entry[]) => entries.find((e) => !e.read && e.first_page !== opened?.first_page) ?? null;
  const after = unread(list.slice(at + 1));
  if (after) return after;
  for (const other of (["core", ...GROUPS] as const).filter((k) => k !== own)) {
    const found = unread(await wholeList(caseId, other));
    if (found) return found;
  }
  return unread(list.slice(0, at + 1));
}
