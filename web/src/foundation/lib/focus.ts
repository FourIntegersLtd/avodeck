import { api, unwrap, type Schemas } from "../platform-client";
import { useResource, type Resource } from "./useResource";

export type FocusChoice = Schemas["FocusChoice"];

/** What the server says about focused review for one case (`GET /v1/cases/{id}/focus-choice`): whether the staff flag
 * is on for the case's named expert (`available`), the choice saved on the case, the expert's default for new cases and the
 * resolved `on`. Nothing is worked out in the browser. With no case there is nothing to ask and no data. A change to
 * the case (such as the setup screen's switch) empties this answer, so the next screen asks again. */
export function useFocusChoice(caseId: string | undefined): Resource<FocusChoice | undefined> {
  return useResource(
    () => (caseId ? unwrap(api.GET("/v1/cases/{case_id}/focus-choice", { params: { path: { case_id: caseId } } })) : Promise.resolve(undefined)),
    [caseId],
    { cache: "foundation/lib/focus#useFocusChoice:found" },
  );
}

/** Whether focused review is on for the case. Use it where a case is in scope instead of `useFlag("focus_filter")`.
 * Still loading, failed to load, no case and "not on" all read as off, so unfinished work never shows by accident. */
export function useFocusOn(caseId: string | undefined): boolean {
  return useFocusChoice(caseId).data?.on === true;
}
