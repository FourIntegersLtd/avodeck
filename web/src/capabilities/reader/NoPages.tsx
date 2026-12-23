import { useCaseFrame } from "../../foundation/lib/caseFrame";
import { screenPath } from "../../foundation/lib/screens";
import { useResource } from "../../foundation/lib/useResource";
import { api, unwrap } from "../../foundation/platform-client";
import { LinkButton, LoadError, Loading, Notice } from "../../foundation/ui";
import { casePath } from "./data";
import { w } from "./words";

/** The reader on a case with no numbered pages (N-047). Only records files are numbered into pages. */
export function NoPages({ caseId }: { caseId: string }) {
  const { item } = useCaseFrame();
  const summary = useResource(() => unwrap(api.GET("/v1/cases/{case_id}/bundle/summary", casePath(caseId))), [caseId]);
  if (summary.error) return <LoadError onRetry={summary.reload} />;
  if (!summary.data) return <Loading />;
  if (summary.data.documents.some((d) => d.kind === "records")) {
    return (
      <div className="av-page av-stack">
        <h1>{w("no_records.waiting")}</h1>
      </div>
    );
  }
  const add = (item.allowed_actions ?? []).includes("case.upload") ? screenPath("add_papers", { caseId }) : null;
  return (
    <div className="av-page av-stack">
      <h1>{w("no_records.title")}</h1>
      <Notice>
        <p>{w("no_records.lead")}</p>
      </Notice>
      {add && <LinkButton to={add}>{w("no_records.add")}</LinkButton>}
    </div>
  );
}
