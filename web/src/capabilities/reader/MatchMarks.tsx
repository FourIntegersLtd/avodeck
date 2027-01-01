// The words that matched, marked on the page when the expert comes from the groups (decision 0039, when
// focused review is on for the case). The address carries the word ids and the term ids (never the expert's own words: rule 6); the term is
// named from the entry the page was opened for, and the boxes come from the page's words, which the server gives only once
// the page has been read (rule 3), so nothing is marked before that.
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useFocusOn } from "../../foundation/lib/focus";
import { api, unwrap, type Schemas } from "../../foundation/platform-client";
import { pct, type Box } from "./data";

export interface Matched {
  term: string | null;
  boxes: Box[];
}

/** The boxes of the words named in `?match=` and of those `found` since the page was read, once the page is read; the
 * terms named by the ids in `?term_id=` from what the page's own entry says once it is read (`named`). */
export function useMatchMarks(caseId: string, pageNo: number, read: boolean, found: string[] = [], named: NonNullable<Schemas["PileEntry"]["matched"]> = []): Matched {
  const [params] = useSearchParams();
  const on = useFocusOn(caseId);
  const ids = [...new Set([...(params.get("match") ?? "").split(","), ...found])].filter(Boolean).join(",");
  const wanted = new Set((params.get("term_id") ?? "").split(",").filter(Boolean));
  // A word kept under two issues has two ids: it is one word to the expert.
  const names = named
    .filter((m) => wanted.has(m.term_id) && m.term)
    .map((m) => m.term as string)
    .filter((name, i, all) => all.findIndex((other) => other.toLowerCase() === name.toLowerCase()) === i);
  const term = on && names.length ? names.join(", ") : null;
  const [boxes, setBoxes] = useState<Box[]>([]);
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
