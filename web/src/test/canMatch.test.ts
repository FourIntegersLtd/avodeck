// The quick "no" given before MSW's own matching (server.ts) must never turn down a request MSW would accept.
import { http, HttpResponse, matchRequestUrl } from "msw";
import { describe, expect, it } from "vitest";
import { canMatch } from "./canMatch";
import { server } from "./server";

const ORIGIN = window.location.origin;
const get = (url: string) => ({ method: "GET", url });

const PATHS = [
  "/v1/cases", "/v1/cases/", "/v1/Cases", "/v1/cases/:caseId", "/v1/cases/:case_id/pages/:n/facts", "/v1/cases/:id.json",
  "/v1/cases/:id?", "/v1/cases/:id+", "/v1/cases/*", "*/v1/cases", "*", "/", "/v1/cases/a-b/pages/1", "/v1/me%20x", "/v1/me x",
  "/v1/uploads/:id/parts/:n(\\d+)", `${ORIGIN}/v1/cases`, "http://elsewhere.test/v1/cases", /\/v1\/cases/, "/v1/cases:lint", "v1/cases",
];
const URLS = [
  "/", "/v1/cases", "/v1/cases/", "/v1/CASES", "/v1/cases?status=open&next=/v1/me", "/v1/cases#top", "/v1/cases/c1", "/v1/cases/c1/", "/v1/cases/a%2Fb",
  "/v1/cases/c1.json", "/v1/cases/c1/pages/1/facts", "/v1/cases/a-b/pages/1", "/v1/cases/c1/pages/1/facts/more", "/v1/me%20x", "/v1/uploads/u1/parts/2",
  "/v1/cases:lint", "/v1//cases", "/v1/cases//",
].map((path) => `${ORIGIN}${path}`).concat("http://elsewhere.test/v1/cases");

describe("canMatch", () => {
  it.each(PATHS)("never turns down a request MSW would match: %s", (path) => {
    const wrong = URLS.filter((url) => matchRequestUrl(new URL(url), path).matches && !canMatch("GET", path, get(url)));
    expect(wrong).toEqual([]);
  });

  it("turns down another method, another address and another length", () => {
    expect(canMatch("POST", "/v1/cases", get(`${ORIGIN}/v1/cases`))).toBe(false);
    expect(canMatch("GET", "/v1/me", get(`${ORIGIN}/v1/cases`))).toBe(false);
    expect(canMatch("GET", "/v1/cases/:id", get(`${ORIGIN}/v1/cases/c1/pages`))).toBe(false);
    expect(canMatch("GET", "/v1/cases/:id", get(`${ORIGIN}/v1/cases/c1`))).toBe(true);
    expect(canMatch(/.+/, "/v1/cases", get(`${ORIGIN}/v1/cases`))).toBe(true);
  });

  it("leaves MSW's own rules alone: the newest handler wins, `once` is used once, `all` takes any method", async () => {
    const ask = async (path: string, method = "GET") => (await fetch(`${ORIGIN}${path}`, { method })).text();
    server.use(
      http.get("/v1/things/one", () => HttpResponse.text("once"), { once: true }),
      http.get("/v1/things/:id", ({ params }) => HttpResponse.text(`thing ${String(params.id)}`)),
      http.all("/v1/any", ({ request }) => HttpResponse.text(request.method)),
    );
    server.use(http.get("/v1/things/two", () => HttpResponse.text("newest")));
    expect(await ask("/v1/things/one")).toBe("once");
    expect(await ask("/v1/things/one")).toBe("thing one");
    expect(await ask("/v1/things/two")).toBe("newest");
    expect(await ask("/v1/any", "DELETE")).toBe("DELETE");
    await expect(ask("/v1/nothing-here")).rejects.toThrow(); // still an error, never a silent pass
  });
});
