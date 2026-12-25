import { http, HttpHandler, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { launchJurisdiction } from "./fixtures";
import { canMatch } from "./canMatch";

// MSW asks every handler about every request, and each answer parses the address and reads the cookie store before
// it looks at the method. A screen makes a dozen requests past dozens of handlers, so that was a sixth of the whole
// run. A handler that cannot match now says so at once; one that might still goes through MSW's own matching.
const run = HttpHandler.prototype.run;
HttpHandler.prototype.run = function (args) {
  const { method, path } = this.info;
  return canMatch(method, path, args.request) ? run.call(this, args) : Promise.resolve(null);
};

// The API is mocked per test with MSW (web/AGENTS.md); unhandled requests fail the test.
// `/v1/jurisdictions*` is kept as a baseline default (not reset between tests, like the rest of the
// mocks): account-level screens such as the legal gate read jurisdiction-driven words from it with no
// case in play, so every test gets it for free instead of every caller having to mock it.
export const server = setupServer(
  http.get("/v1/jurisdictions", () => HttpResponse.json([{ code: launchJurisdiction.code, name: launchJurisdiction.name, version: launchJurisdiction.version }])),
  http.get("/v1/jurisdictions/:code", () => HttpResponse.json(launchJurisdiction)),
);
