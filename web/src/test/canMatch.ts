/** False only when an MSW handler for `method` and `path` cannot match the request. Any path with more than plain
 * words and whole `:name` parts is left to MSW, which stays the only judge of a match. */
export function canMatch(method: string | RegExp, path: unknown, request: { method: string; url: string }): boolean {
  if (typeof method === "string" && method.toLowerCase() !== request.method.toLowerCase()) return false;
  if (typeof path !== "string" || !/^(\/(:\w+|[\w.-]+))+$/.test(path)) return true;
  const wanted = path.toLowerCase().split("/");
  const asked = pathOf(request.url).toLowerCase().split("/");
  return wanted.length === asked.length && wanted.every((part, i) => part.startsWith(":") || part === asked[i]);
}

/** The address without its origin, query, fragment or closing slash. */
function pathOf(url: string): string {
  return url.replace(/^[a-z]+:\/\/[^/?#]*/i, "").replace(/[?#].*$/, "").replace(/\/$/, "");
}
