// N-046 (trial half): before the report is served there are no pages it relies on, so the screen says why
// and offers no upload.
import { screen } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { renderAt } from "../../test/render";
import { CASE, concordanceOut, serveConcordance, type PackRun } from "./testing";
import { TRIAL_MESSAGES as M } from "./words";

const url = `/cases/${CASE}/trial-pages`;
const k = (key: string) => M[`trial.${key}`]!;
const NOT_SERVED = "Trial page numbers are matched to the pages your served report relies on. Serve it first.";

describe.each<PackRun>(["launch", "fixture"])("under the %s packs", (run) => {
  test("before serving, says why, links to the report and offers no upload", async () => {
    // The page numbers' own answer says whether the report is served (ConcordanceOut.served).
    const empty = concordanceOut({ bundle: null, rows: [], counts: { matched: 0, to_confirm: 0, missing: 0 } });
    serveConcordance(run, { ...empty, served: false } as typeof empty);
    const { container } = renderAt(url);
    expect(await screen.findByText(NOT_SERVED)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: k("go_to_report") })).toHaveAttribute("href", `/cases/${CASE}/report`);
    expect(container.querySelector('input[type="file"]')).toBeNull();
  });
});
