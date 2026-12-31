import { useCaseFrame } from "../../foundation/lib/caseFrame";
import { useRecordsAdded } from "../../foundation/lib/useRecordsAdded";
import { LoadError, Loading, NoRecordsYet } from "../../foundation/ui";
import { w } from "./words";

/** The reader on a case with no numbered pages (N-047). Only records files are numbered into pages. */
export function NoPages({ caseId }: { caseId: string }) {
  const { item } = useCaseFrame();
  const { added, error, reload } = useRecordsAdded(caseId);
  if (error) return <LoadError onRetry={reload} />;
  if (added === undefined) return <Loading />;
  return (
    <div className="av-page">
      {added ? <h1>{w("no_records.waiting")}</h1> : <NoRecordsYet caseId={caseId} actions={item.allowed_actions} />}
    </div>
  );
}
