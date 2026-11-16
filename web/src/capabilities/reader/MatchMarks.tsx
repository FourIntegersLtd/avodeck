// The words that matched, marked on the page when the expert comes from the groups (decision 0039, flag
// `focus_filter`). The address carries the word ids and the term; the boxes come from the page's words, which the server
// gives only once the page has been read (rule 3), so nothing is marked before that.
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useFlag } from "../../foundation/lib/flags";
import { api, unwrap } from "../../foundation/platform-client";
import { pct, type Box } from "./data";

export interface Matched {
  term: string | null;
  boxes: Box[];
}

/** The boxes of the words named in `?match=`, once the page is read; the term named in `?term=`. */
export function useMatchMarks(caseId: string, pageNo: number, read: boolean): Matched {
  const [params] = useSearchParams();
  const on = useFlag("focus_filter");
  const ids = (params.get("match") ?? "").split(",").filter(Boolean).join(",");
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
  return { term: params.get("term"), boxes };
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
