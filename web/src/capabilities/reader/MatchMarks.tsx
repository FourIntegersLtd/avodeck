// The words that matched, marked on the page when the expert comes from the groups (decision 0039, when
// focused review is on for the case). The address carries the word ids and the term ids (never the expert's own words: rule 6); the term is
// named from the groups' own list of terms, and the boxes come from the page's words, which the server gives only once
// the page has been read (rule 3), so nothing is marked before that.
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useFocusOn } from "../../foundation/lib/focus";
import { api, unwrap } from "../../foundation/platform-client";
import { pct, type Box } from "./data";

export interface Matched {
  term: string | null;
  boxes: Box[];
}

/** The boxes of the words named in `?match=` and of those `found` since the page was read, once the page is read; the terms named by the ids in `?term_id=`. */
export function useMatchMarks(caseId: string, pageNo: number, read: boolean, found: string[] = []): Matched {
  const [params] = useSearchParams();
  const on = useFocusOn(caseId);
  const ids = [...new Set([...(params.get("match") ?? "").split(","), ...found])].filter(Boolean).join(",");
  const termIds = (params.get("term_id") ?? "").split(",").filter(Boolean).join(",");
  const [boxes, setBoxes] = useState<Box[]>([]);
  const [term, setTerm] = useState<string | null>(null);
  useEffect(() => {
    setTerm(null);
    if (!on || !termIds || !ids) return;
    let current = true;
    unwrap(api.GET("/v1/cases/{case_id}/entries", { params: { path: { case_id: caseId }, query: { limit: 1 } } }))
      .then(({ terms }) => {
        if (!current) return;
        const wanted = new Set(termIds.split(","));
        // A word kept under two issues has two ids: it is one word to the expert.
        const names = terms
          .filter((t) => wanted.has(t.id))
          .map((t) => t.term)
          .filter((name, i, all) => all.findIndex((other) => other.toLowerCase() === name.toLowerCase()) === i);
        setTerm(names.length ? names.join(", ") : null);
      })
      .catch(() => undefined); // the words are named only when the list says so
    return () => {
      current = false;
    };
  }, [on, termIds, ids, caseId]);
  useEffect(() => {
    setBoxes([]);
    if (!on || !read || !ids) return;
    let current = true;
    unwrap(api.GET("/v1/cases/{case_id}/pages/{page_no}/words", { params: { path: { case_id: caseId, page_no: String(pageNo) } } }))
      .then(({ words }) => {
        if (!current) return;
        const wanted = new Set(ids.split(","));
        setBoxes(words.filter((word) => wanted.has(word.word_id) && word.box).map((word) => word.box as Box));
      })
      .catch(() => undefined); // the page's words are not there yet (not read): nothing is marked
    return () => {
      current = false;
    };
  }, [on, read, ids, caseId, pageNo]);
  return { term, boxes };
}

export function MatchMarks({ boxes }: { boxes: Box[] }) {
  return (
    <>
      {boxes.map((b, i) => (
        <span
          key={i}
          data-testid={`match-mark-${i}`}
          className="rd-hit rd-hit--match"
          style={{ left: pct(b.x0), top: pct(b.y0), width: pct(b.x1 - b.x0), height: pct(b.y1 - b.y0) }}
          aria-hidden="true"
        />
      ))}
    </>
  );
}
