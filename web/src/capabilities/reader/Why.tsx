// Why an entry is in the reading order (decision 0048, seventh review C), on its row and on its own page. Before the page
// is read the server sends none of it, and nothing is shown (rule 3).
import { useEffect, useState } from "react";
import { api, unwrap, type Schemas } from "../../foundation/platform-client";
import { w } from "./words";

type Entry = Schemas["PileEntry"];

/** The two lists of the reading order, and the check of the entries with no link found, which has an address too. */
export const GROUPS = ["to_read", "other"] as const;
export type Group = (typeof GROUPS)[number];
export type ListKey = Group | "check";
export const isList = (v: string | null): v is ListKey => v === "check" || GROUPS.includes(v as Group);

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
function raiseText(raise: NonNullable<Entry["raises"]>[number]): string {
  const search = w(`piles.route_${raise.route}`);
  const detail = raise.term ? w("piles.why_term", { term: raise.term }) : raise.reason_key ? reasonText(raise.reason_key, raise.label) : null;
  const why = detail ? w("piles.why_detail", { search, detail }) : search;
  return raise.mention ? w("piles.why_mention", { why, mention: w(`piles.mention_${raise.mention}`) }) : why;
}

/** The plain words for why a page was to be read: the dates and kinds the expert reads in full, what we could not
 * read, or what the extra check found (named by the pack). Never a key. */
const CORE = ["period", "undated", "kind", "source"] as const;
const FAILED = ["no_words", "ocr_failed", "extraction_failed", "too_long"] as const;

function owedText(owed: NonNullable<Entry["obligations"]>[number]): string {
  if (owed.origin === "core") return w(`piles.core_${CORE.find((k) => k === owed.label_key) ?? "kind"}`);
  const failed = FAILED.find((k) => k === owed.label_key);
  if (owed.origin === "processing_exception") return failed ? w(`piles.owed_${failed}`) : (owed.label ?? w("piles.owed_unchecked"));
  return owed.label ?? w("piles.owed_extra_check");
}

export function Why({ entry }: { entry: Entry }) {
  const lines = entry.read ? [...(entry.obligations ?? []).map(owedText), ...(entry.raises ?? []).map(raiseText)] : [];
  if (lines.length === 0) return null;
  return (
    <div className="rd-pile-entry__why">
      <ul aria-label={w("piles.why")}>
        {[...new Set(lines)].map((line) => (
          <li key={line}>{line}</li>
        ))}
      </ul>
    </div>
  );
}

interface OpenedEntry {
  opened: { entry: Entry } | null;
  /** The entry was looked for: with none `opened` it is gone, or could not be had. */
  settled: boolean;
}

/** The entry this page was opened for, asked for by its id once the page is read, so its reasons and words are here
 * without going back, wherever the entry now is in the lists. None before the read, and when the entry is gone.
 * `round` goes up when the page is read again, so that the entry is asked for anew. */
export function useOpenedEntry(caseId: string, entryId: string | null, read: boolean, round = 0): OpenedEntry {
  const [found, setFound] = useState<OpenedEntry>({ opened: null, settled: false });
  useEffect(() => {
    setFound({ opened: null, settled: false });
    if (!read || !entryId) return;
    let current = true;
    unwrap(api.GET("/v1/cases/{case_id}/entries", { params: { path: { case_id: caseId }, query: { entry_id: entryId } } }))
      .then(({ entries }) => {
        const entry = entries.find((e) => e.id === entryId && e.read);
        if (current) setFound({ opened: entry ? { entry } : null, settled: true });
      })
      .catch(() => current && setFound({ opened: null, settled: true })); // the page is still read; its reasons are on its row in the list
    return () => {
      current = false;
    };
  }, [caseId, entryId, read, round]);
  return found;
}
