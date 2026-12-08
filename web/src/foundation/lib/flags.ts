import { api, unwrap } from "../platform-client";
import { useResource } from "./useResource";

/** Whether a feature flag is on for the signed-in person. The server decides (`GET /v1/feature-flags`, staff-set
 * per person, organisation or cell); a flag it does not name, one still loading and one that failed to load all read
 * as off, so unfinished work never shows by accident. */
export function useFlag(key: string): boolean {
  const found = useResource(() => unwrap(api.GET("/v1/feature-flags")), [], { cache: "foundation/lib/flags#useFlag:found" });
  return found.data?.flags?.[key] === true;
}
