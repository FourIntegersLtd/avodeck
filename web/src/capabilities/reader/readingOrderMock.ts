// A reading order for the tests: entries in their groups, answered as `GET /entries` answers (one entry by its id, the
// must-read core, or one group), and read state that changes when an entry is read.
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

export function mockOrder(entries: Entry[], { terms = [], choice, part = 500 }: { terms?: Schemas["PileList"]["terms"]; choice?: Partial<Schemas["FocusChoice"]>; part?: number } = {}) {
  const reader = mockReader(launchPack, { flags: { focus_filter: true }, focusChoice: choice });
  const now = { entries, reader, asked: [] as URLSearchParams[] };
  server.use(
    http.get(C, () => json(theCase({ allowed_actions: [...EXPERT_ACTIONS, "focus.spot_check"] }))),
    http.get(`${C}/entries`, ({ request }) => {
      const query = new URL(request.url).searchParams;
      now.asked.push(query);
      const must = now.entries.filter((e) => e.core);
      const inCore = query.get("core") === "true";
      const listed = query.has("entry_id") ? now.entries.filter((e) => e.id === query.get("entry_id")) : inCore ? must : now.entries.filter((e) => !query.has("pile") || e.band === query.get("pile"));
      const from = Number(query.get("cursor") ?? 0);
      const to = from + Math.min(part, Number(query.get("limit") ?? 100));
      return json({
        status: "ready", focus_version: 1, terms, entries: listed.slice(from, to), next_cursor: to < listed.length ? to : null,
        counts: Object.fromEntries(GROUPS.map((g) => [g, now.entries.filter((e) => e.band === g).length])),
        ...(inCore ? { core_total: must.length, core_read: must.filter((e) => e.read).length } : {}),
      });
    }),
    http.post(`${C}/entries/:id/read`, ({ params }) => {
      now.entries = now.entries.map((e) => (e.id === params.id ? { ...e, read: true, locked: false } : e));
      return json({ entry_id: params.id, pages_read: [], read: true });
    }),
    http.get(`${C}/focus/spot-check`, () => json(NOT_DRAWN)),
  );
  return now;
}
