// Why an entry is in the reading order (decision 0048), on its row and on its own page. Until its page is read (`locked`)
// only the searches are named, whatever else was sent (rule 3).
import { useEffect, useState } from "react";
import { api, unwrap, type Schemas } from "../../foundation/platform-client";
import { w } from "./words";

type Entry = Schemas["PileEntry"];
type Terms = Schemas["PileList"]["terms"];

/** The list an entry was opened from: one group, or the ones to read in full whatever their group. */
export const GROUPS = ["match", "possible", "always", "unreadable", "none", "unsorted"] as const;
export type Group = (typeof GROUPS)[number];
export type ListKey = Group | "core";
export const isList = (v: string | null): v is ListKey => v === "core" || GROUPS.includes(v as Group);
export const listQuery = (list: ListKey) => (list === "core" ? { core: true } : { pile: list });

/** The words to mark: those the expert's own words matched, else the ones another search pointed at. */
export function foundWords(entry: { matched?: Entry["matched"]; raises?: Entry["raises"] }): string[] {
  const matched = entry.matched ?? [];
  return [...new Set((matched.length ? matched : (entry.raises ?? [])).flatMap((m) => m.word_ids))];
}

/** The reasons the searches add themselves; every other one is the case pack's and is sent with its words. */
const OWN_REASONS = ["listed_code", "page_meaning", "issue_text"] as const;

/** A reason with no words is never shown as its code: only that a search raised the entry. */
function reasonText(key: string, label: string | null): string {
  const own = OWN_REASONS.find((k) => k === key);
  return label ?? w(own ? `piles.reason_${own}` : "piles.reason_unnamed");
}

/** One reason in plain words: the search, then the expert's word or the reason's name, then how it was mentioned. */
function raiseText(raise: Entry["raises"][number], terms: Terms): string {
  const search = w(`piles.route_${raise.route}`);
  const term = terms.find((x) => x.id === raise.term_id)?.term;
  const detail = term ? w("piles.why_term", { term }) : raise.reason_key ? reasonText(raise.reason_key, raise.label) : null;
  const why = detail ? w("piles.why_detail", { search, detail }) : search;
  return raise.mention ? w("piles.why_mention", { why, mention: w(`piles.mention_${raise.mention}`) }) : why;
}

/** `list`: on a row of the reading order, where it also says what the searches did: moved the entry up or, for one to
 * read in full, only found it as well. */
export function Why({ entry, terms, list = false }: { entry: Entry; terms: Terms; list?: boolean }) {
  const lines = !entry.locked && entry.raises.length > 0 ? entry.raises.map((r) => raiseText(r, terms)) : entry.routes.map((r) => w(`piles.route_${r}`));
  if (lines.length === 0) return null;
  return (
    <div className="rd-pile-entry__why">
      {list && <p>{w(entry.core ? "piles.also_found_by" : "piles.moved_up_by")}</p>}
      <ul aria-label={w("piles.why")}>
        {[...new Set(lines)].map((line) => (
          <li key={line}>{line}</li>
        ))}
      </ul>
      {entry.locked && <p>{w("piles.why_locked")}</p>}
    </div>
  );
}

interface OpenedEntry {
  opened: { entry: Entry; terms: Terms } | null;
  /** The entry was looked for: with none `opened` it is gone, or could not be had. */
  settled: boolean;
}

/** The entry this page was opened for, asked for by its id once the page is read, so its reasons and words are here
 * without going back, wherever the entry now is in the lists. None before the read, and when the entry is gone. */
export function useOpenedEntry(caseId: string, entryId: string | null, read: boolean): OpenedEntry {
  const [found, setFound] = useState<OpenedEntry>({ opened: null, settled: false });
  useEffect(() => {
    setFound({ opened: null, settled: false });
    if (!read || !entryId) return;
    let current = true;
    unwrap(api.GET("/v1/cases/{case_id}/entries", { params: { path: { case_id: caseId }, query: { entry_id: entryId } } }))
      .then(({ entries, terms }) => {
        const entry = entries.find((e) => e.id === entryId && !e.locked);
        if (current) setFound({ opened: entry ? { entry, terms } : null, settled: true });
      })
      .catch(() => current && setFound({ opened: null, settled: true })); // the page is still read; its reasons are on its row in the list
    return () => {
      current = false;
    };
  }, [caseId, entryId, read]);
  return found;
}
