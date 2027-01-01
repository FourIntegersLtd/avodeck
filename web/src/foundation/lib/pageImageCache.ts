// A page's picture for the reader and the consultation page: the bytes FastAPI streams become an object URL (no base64 copy of the page in
// memory), and the last few pages are kept so flipping back does not fetch and decrypt the page again.
// Nothing is written to disk and nothing outlives the tab: the server's no-store stays honoured.
import { api, onMutation, onSignedOut, unwrap } from "../platform-client";
// Other caches that belong to the same case (the bundle page list) register here to be released together.
const forgetters = new Set<() => void>();
export function onForgetPages(fn: () => void): void {
  forgetters.add(fn);
}

/** How many pages are kept; a page picture is a few hundred KB, so this stays small. */
export const KEEP_PAGES = 6;

interface Kept {
  url: Promise<string>;
  made?: string; // set once the picture has arrived
  version?: string; // which version of the picture it is (its ETag)
}

const kept = new Map<string, Kept>();

async function fetchPage(caseId: string, pageNo: number, noteVersion: (version: string | undefined) => void): Promise<string> {
  const answer = api.GET("/v1/cases/{case_id}/pages/{page_no}/image", { params: { path: { case_id: caseId, page_no: pageNo } }, parseAs: "blob" });
  const blob = await unwrap(answer);
  noteVersion((await answer).response.headers.get("etag")?.replace(/"/g, ""));
  return URL.createObjectURL(blob as Blob);
}

function release(page: Kept) {
  if (page.made) URL.revokeObjectURL(page.made);
  else page.url.then((made) => URL.revokeObjectURL(made)).catch(() => undefined);
}

/** The object URL for a page, fetched once and kept while it is among the last `KEEP_PAGES` pages looked at. */
export function pageImage(caseId: string, pageNo: number): Promise<string> {
  const key = `${caseId}/${pageNo}`;
  const seen = kept.get(key);
  if (seen) {
    kept.delete(key);
    kept.set(key, seen); // the most recently used goes last
    return seen.url;
  }
  let version: string | undefined;
  const page: Kept = { url: fetchPage(caseId, pageNo, (v) => (version = v)) };
  kept.set(key, page);
  page.url.then(
    (made) => {
      page.made = made;
      page.version = version;
    },
    () => {
      if (kept.get(key) === page) kept.delete(key);
    },
  );
  for (const [oldest, old] of kept) {
    if (kept.size <= KEEP_PAGES) break;
    kept.delete(oldest);
    release(old);
  }
  return page.url;
}

/** The object URL of a page already fetched, at once (so a page seen before opens without an empty frame). */
export function peekPage(caseId: string, pageNo: number): string | null {
  return kept.get(`${caseId}/${pageNo}`)?.made ?? null;
}

/** Which version of the page's picture is the kept one (what a read of it names); null when none is kept. */
export function pageVersion(caseId: string, pageNo: number): string | null {
  return kept.get(`${caseId}/${pageNo}`)?.version ?? null;
}

/** Releases every kept page (leaving the case, or a test). */
export function forgetPages() {
  for (const page of kept.values()) release(page);
  kept.clear();
  forgetSmallPages();
  for (const fn of forgetters) fn();
}

// Signing out, or a session that ends, leaves no patient's page in memory. The next person on this tab is then sent the
// pictures by the server, which records what each person opened.
onSignedOut(forgetPages);
onMutation(({ path }) => path === "/v1/auth/sign-out" && forgetPages());

/** Releases one kept page, so the next look fetches it again (after it was turned or replaced). */
export function forgetPage(caseId: string, pageNo: number) {
  const key = `${caseId}/${pageNo}`;
  const page = kept.get(key);
  kept.delete(key);
  if (page) release(page);
  const strip = small.get(key); // the strip's picture of the same page is as old
  small.delete(key);
  strip?.then((made) => URL.revokeObjectURL(made)).catch(() => undefined);
}

/** How many small pictures the page strip keeps (a few KB each). */
export const KEEP_SMALL = 120;
const small = new Map<string, Promise<string>>();

/** A page's small picture for the page strip, fetched only when its place in the strip is drawn. */
export function smallPageImage(caseId: string, pageNo: number): Promise<string> {
  const key = `${caseId}/${pageNo}`;
  const seen = small.get(key);
  if (seen) {
    small.delete(key);
    small.set(key, seen);
    return seen;
  }
  const url = unwrap(api.GET("/v1/cases/{case_id}/pages/{page_no}/image", { params: { path: { case_id: caseId, page_no: pageNo }, query: { size: "small" } }, parseAs: "blob" })).then((blob) => URL.createObjectURL(blob as Blob));
  small.set(key, url);
  url.catch(() => {
    if (small.get(key) === url) small.delete(key);
  });
  for (const [oldest, old] of small) {
    if (small.size <= KEEP_SMALL) break;
    small.delete(oldest);
    old.then((made) => URL.revokeObjectURL(made)).catch(() => undefined);
  }
  return url;
}

/** Releases every small picture (leaving the case, or a test). */
export function forgetSmallPages() {
  for (const url of small.values()) url.then((made) => URL.revokeObjectURL(made)).catch(() => undefined);
  small.clear();
}
