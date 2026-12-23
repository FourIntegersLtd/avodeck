import { api, unwrap } from "../platform-client";
import { useResource } from "./useResource";

/** Whether any records file has been added to the case (only records are numbered into pages). `added` is
 *  undefined until the answer arrives, or if it cannot be loaded. */
export function useRecordsAdded(caseId: string) {
  const summary = useResource(() => unwrap(api.GET("/v1/cases/{case_id}/bundle/summary", { params: { path: { case_id: caseId } } })), [caseId]);
  return {
    added: summary.data?.documents.some((d) => d.kind === "records"),
    loading: summary.loading,
    error: summary.error,
    reload: summary.reload,
  };
}
