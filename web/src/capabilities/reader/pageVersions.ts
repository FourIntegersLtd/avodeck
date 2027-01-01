// Which picture of a page the server sent: the ETag of each full-size page picture, noted as it arrives, so that
// "I've read this page" names the picture that was on the screen (P1b). Ids only, kept in memory.
import { onForgetPages } from "../../foundation/lib/pageImageCache";
import { api } from "../../foundation/platform-client";

const versions = new Map<string, string>();

api.use({
  onResponse({ request, response }) {
    const url = new URL(request.url);
    const found = /\/v1\/cases\/([^/]+)\/pages\/(\d+)\/image$/.exec(url.pathname);
    if (!found || url.searchParams.get("size") === "small" || !response.ok) return;
    const etag = response.headers.get("etag");
    if (etag) versions.set(`${found[1]}/${found[2]}`, etag.replace(/"/g, ""));
  },
});
onForgetPages(() => versions.clear());

export function pageVersion(caseId: string, pageNo: number): string | null {
  return versions.get(`${caseId}/${pageNo}`) ?? null;
}
