// S11 on a case with nothing found (N-047): without records it says to add them; with them, the timeline as usual.
import type { ReactNode } from "react";
import { screenPath } from "../../foundation/lib/screens";
import { useResource } from "../../foundation/lib/useResource";
import { api, unwrap } from "../../foundation/platform-client";
import { LinkButton, Loading, Notice } from "../../foundation/ui";
import { casePath } from "./shared";
import { w } from "./words";

export function NoRecords({ caseId, actions, children }: { caseId: string; actions?: string[] | null; children: ReactNode }) {
  const summary = useResource(() => unwrap(api.GET("/v1/cases/{case_id}/bundle/summary", casePath(caseId))), [caseId]);
  if (summary.loading && !summary.data) return <Loading />;
  if (!summary.data || summary.data.documents.some((d) => d.kind === "records")) return children;
  const add = actions?.includes("case.upload") ? screenPath("add_papers", { caseId }) : null;
  return (
    <div className="av-stack">
      <h3>{w("timeline.no_records.title")}</h3>
      <Notice>
        <p>{w("timeline.no_records.lead")}</p>
      </Notice>
      {add && <LinkButton to={add}>{w("timeline.no_records.add")}</LinkButton>}
    </div>
  );
}
