// S17 Final check with the AI screening (P5b): how many pages it marked as possibly linked to an issue are not
// opened, by page number only, and the warning when the share marked clearly linked is over the pack's limit.
// Neither stops signing.
import { screen, within } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { CASE_A } from "../../test/fixtures";
import { axeViolations, renderAt } from "../../test/render";
import { launchWords } from "../setup/testing";
import { finalCheck, serve, type PackRun } from "./testing";
import { REPORT_MESSAGES as M } from "./words";

const url = `/cases/${CASE_A}/final-check`;
const TITLE = "report.check.may.title";

describe.each<PackRun>(["launch", "fixture"])("under the %s packs", (run) => {
  test("the count and page numbers of the may pages not opened, as links", async () => {
    serve(run, { check: finalCheck({ screening: { may_pages: [3, 8] } }) });
    const { container } = renderAt(url);
    const section = await screen.findByRole("region", { name: M[TITLE]! });
    expect(within(section).getByText(/You have not opened 2 pages/)).toBeInTheDocument();
    expect(within(section).getAllByRole("link").map((a) => [a.textContent, a.getAttribute("href")])).toEqual(
      [3, 8].map((n) => [`Page ${n}`, `/cases/${CASE_A}/read/${n}`]),
    );
    expect(within(section).queryByText(/limit set/)).toBeNull();
    if (run === "fixture") expect(document.body.textContent).not.toMatch(launchWords());
    expect(await axeViolations(container)).toEqual([]);
  });

  test("the share warning appears when the server sends the counts", async () => {
    serve(run, { check: finalCheck({ screening: { may_pages: [], share_clear: 6, share_screened: 9 } }) });
    renderAt(url);
    expect(await screen.findByText(/marked 6 of the 9 entries it looked at/)).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: M[TITLE]! })).toBeNull();
  });

  test("nothing is shown without screening facts", async () => {
    serve(run, { check: finalCheck() });
    renderAt(url);
    await screen.findByRole("heading", { level: 1 });
    expect(screen.queryByRole("region", { name: M[TITLE]! })).toBeNull();
    expect(screen.queryByText(/limit set/)).toBeNull();
  });
});
