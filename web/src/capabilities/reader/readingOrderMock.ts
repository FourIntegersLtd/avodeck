// A reading order for the tests: the entries in the order given, answered as `GET /entries` (one entry by its id, or one
// of the two lists) and `GET /entries/next` (the first unread one after the entry asked from) answer, and read state
// that changes when an entry is read. How the real order is made is pinned by the server's own tests.
import type { Schemas } from "../../foundation/platform-client";
import { launchPack } from "../../test/fixtures";
import { http, json, server } from "../../test/api";
import { CASE_ID, EXPERT_ACTIONS, theCase } from "./testData";
import { mockReader } from "./testing";

type Entry = Schemas["PileEntry"];
const C = `/v1/cases/${CASE_ID}`;
const LISTS = ["to_read", "other"] as const;

export const entryId = (page: number) => `00000000-0000-4000-8000-${String(page).padStart(12, "0")}`;
/** An entry as the server sends it before its page is read: nothing but where it is. */
export const orderEntry = (page: number, over: Partial<Entry> = {}) =>
  ({ id: entryId(page), first_page: page, section_position: page, list: "other", sort_order: 5, read: false, ...over }) as Entry;

/** The answer the server gives before anything was drawn: it leaves out every field about a draw (its test pins these
 * five), though the generated type lists them. */
const NOT_DRAWN = { drawn: false, answered: false, focus_version: 1, entries: [], sample_size: 100 };

export function mockOrder(entries: Entry[], { choice, status = "ready", updating = false, checking = false }: { choice?: Partial<Schemas["FocusChoice"]>; status?: Schemas["PileList"]["status"]; updating?: boolean; checking?: boolean } = {}) {
  const reader = mockReader(launchPack, { flags: { focus_filter: true }, focusChoice: choice });
  const now = { entries, reader, status, updating, checking, asked: [] as URLSearchParams[], nextAsked: [] as Array<string | null> };
  const sorted = () => (now.status === "ready" || now.status === "partial" ? now.entries : []); // no order, no entries
  server.use(
    http.get(C, () => json(theCase({ allowed_actions: [...EXPERT_ACTIONS, "focus.spot_check"] }))),
    http.get(`${C}/entries`, ({ request }) => {
      const query = new URL(request.url).searchParams;
      now.asked.push(query);
      const listed = query.has("entry_id") ? sorted().filter((e) => e.id === query.get("entry_id")) : sorted().filter((e) => !query.has("list") || e.list === query.get("list"));
      const from = Number(query.get("cursor") ?? 0);
      const to = from + Number(query.get("limit") ?? 100);
      return json({
        status: now.status, focus_version: 1, entries: listed.slice(from, to), next_cursor: to < listed.length ? to : null,
        counts: Object.fromEntries(LISTS.map((l) => [l, sorted().filter((e) => e.list === l).length])),
        ...(now.updating ? { updating: true } : {}), // sent only while the same focus is sorted again
        ...(now.checking ? { checking: true } : {}), // sent only while the pages are being checked
      });
    }),
    http.get(`${C}/entries/next`, ({ request }) => {
      const after = new URL(request.url).searchParams.get("after");
      now.nextAsked.push(after);
      const at = sorted().findIndex((e) => e.id === after);
      const ahead = [...sorted().slice(at + 1), ...sorted().slice(0, at + 1)];
      return json({ status: now.status, entry: ahead.find((e) => !e.read || e.read_again) ?? null });
    }),
    http.post(`${C}/entries/:id/read`, ({ params }) => {
      now.entries = now.entries.map((e) => (e.id === params.id ? { ...e, read: true, list: "other" as const, read_again: undefined } : e));
      reader.read = true; // the server opens the suggestions once the entry's page is read
      return json({ entry_id: params.id, pages_read: [], read: true });
    }),
    http.get(`${C}/focus/spot-check`, () => json(NOT_DRAWN)),
  );
  return now;
}
