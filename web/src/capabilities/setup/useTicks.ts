// Ticking words on "Issues in this case". A click shows at once and is sent straight away; a second click on the same
// word waits for the first answer and carries its version, so no click is lost and none is refused as out of date.
import { useRef, useState } from "react";
import { api, ifMatch, unwrap, type Schemas } from "../../foundation/platform-client";
import { versionTag } from "./shared";

type Term = Schemas["IssueTermOut"];

export function useTicks(caseId: string, reload: () => void) {
  // What the expert last did to a word; `version` is missing until the server has answered.
  const [mine, setMine] = useState<Record<string, { ticked: boolean; version?: number }>>({});
  const sending = useRef(new Map<string, Promise<number>>());

  /** The word as the expert left it, until the server's own copy has caught up. */
  const shown = (term: Term): Term => {
    const did = mine[term.id];
    if (!did || (did.version !== undefined && did.version <= term.version)) return term;
    return { ...term, ticked: did.ticked, version: did.version ?? term.version };
  };

  const tick = async (term: Term, ticked: boolean) => {
    const send = async (version: number) => {
      const out = await unwrap(api.PATCH("/v1/cases/{case_id}/focus/terms/{term_id}", { params: { path: { case_id: caseId, term_id: term.id } }, body: { ticked }, headers: ifMatch(versionTag(version)) }));
      return out.version;
    };
    const before = sending.current.get(term.id);
    const now = before ? before.then(send) : send(term.version);
    sending.current.set(term.id, now);
    setMine((all) => ({ ...all, [term.id]: { ticked } }));
    const last = () => sending.current.get(term.id) === now;
    try {
      const version = await now;
      if (!last()) return;
      setMine((all) => ({ ...all, [term.id]: { ticked, version } }));
      reload();
    } catch (err) {
      if (!last()) return; // the click after this one fails with it, and says so once
      // An earlier click may have been kept, or this one kept and its answer lost: only the server knows.
      setMine(({ [term.id]: _dropped, ...rest }) => rest);
      reload();
      throw err;
    } finally {
      if (last()) sending.current.delete(term.id);
    }
  };

  /** Waits for every click still on its way; false when one was refused. */
  const settled = async () => (await Promise.allSettled(sending.current.values())).every((r) => r.status === "fulfilled");

  return { shown, tick, settled };
}
