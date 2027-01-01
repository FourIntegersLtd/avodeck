// A reading order for the tests: the entries in the order given, answered as `GET /entries` (one entry by its id, the
// must-read core, or one group) and `GET /entries/next` (the first unread one after the entry asked from) answer, and
// read state that changes when an entry is read. How the real order is made is pinned by the server's own tests.
import type { Schemas } from "../../foundation/platform-client";
import { launchPack } from "../../test/fixtures";
import { http, json, server } from "../../test/api";
import { CASE_ID, EXPERT_ACTIONS, theCase } from "./testData";
import { mockReader } from "./testing";

type Entry = Schemas["PileEntry"];
type Group = Entry["band"];
const C = `/v1/cases/${CASE_ID}`;
const GROUPS: Group[] = ["match", "possible", "always", "unreadable", "none", "unsorted"];

export const entryId = (page: number) => `00000000-0000-4000-8000-${String(page).padStart(12, "0")}`;
export const orderEntry = (page: number, over: Partial<Entry> = {}): Entry => ({
  id: entryId(page), kind: "consultation", event_date: "2021-03-03", band: "match", first_page: page, last_page: page, read: false,
  matched: [], core: false, core_reason: null, routes: [], locked: true, raises: [], ...over,
});

/** The answer the server gives before anything was drawn: it leaves out every field about a draw (its test pins these
 * five), though the generated type lists them. */
const NOT_DRAWN = { drawn: false, answered: false, focus_version: 1, entries: [], sample_size: 100 };

export function mockOrder(entries: Entry[], { terms = [], choice, status = "ready", updating = false }: { terms?: Schemas["PileList"]["terms"]; choice?: Partial<Schemas["FocusChoice"]>; status?: Schemas["PileList"]["status"]; updating?: boolean } = {}) {
  const reader = mockReader(launchPack, { flags: { focus_filter: true }, focusChoice: choice });
  const now = { entries, reader, status, updating, asked: [] as URLSearchParams[], nextAsked: [] as Array<string | null> };
  const sorted = () => (now.status === "ready" || now.status === "partial" ? now.entries : []); // no order, no entries
  server.use(
    http.get(C, () => json(theCase({ allowed_actions: [...EXPERT_ACTIONS, "focus.spot_check"] }))),
    http.get(`${C}/entries`, ({ request }) => {
      const query = new URL(request.url).searchParams;
      now.asked.push(query);
      const must = sorted().filter((e) => e.core);
      const inCore = query.get("core") === "true";
      const listed = query.has("entry_id") ? sorted().filter((e) => e.id === query.get("entry_id")) : inCore ? must : sorted().filter((e) => !query.has("pile") || e.band === query.get("pile"));
      const from = Number(query.get("cursor") ?? 0);
      const to = from + Number(query.get("limit") ?? 100);
      return json({
        status: now.status, focus_version: 1, terms, entries: listed.slice(from, to), next_cursor: to < listed.length ? to : null,
        counts: Object.fromEntries(GROUPS.map((g) => [g, sorted().filter((e) => e.band === g).length])),
        ...(inCore ? { core_total: must.length, core_read: must.filter((e) => e.read).length } : {}),
        ...(now.updating ? { updating: true } : {}), // sent only while the same focus is sorted again
      });
    }),
    http.get(`${C}/entries/next`, ({ request }) => {
      const after = new URL(request.url).searchParams.get("after");
      now.nextAsked.push(after);
      const at = sorted().findIndex((e) => e.id === after);
      const ahead = [...sorted().slice(at + 1), ...sorted().slice(0, at + 1)];
      return json({ status: now.status, entry: ahead.find((e) => !e.read) ?? null });
    }),
    http.post(`${C}/entries/:id/read`, ({ params }) => {
      now.entries = now.entries.map((e) => (e.id === params.id ? { ...e, read: true, locked: false } : e));
      reader.read = true; // the server opens the suggestions once the entry's page is read
      return json({ entry_id: params.id, pages_read: [], read: true });
    }),
    http.get(`${C}/focus/spot-check`, () => json(NOT_DRAWN)),
  );
  return now;
}
