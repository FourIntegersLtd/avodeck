// U-056 (trial half): before the report is served there is no discussion to set up, so the screen says why
// instead of offering a form the server would refuse.
import { screen } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { http, json, server } from "../../test/api";
import { renderAt } from "../../test/render";
import { CASE, serveMeeting, type PackRun } from "./testing";
import { TRIAL_MESSAGES as M } from "./words";

const url = `/cases/${CASE}/joint-statement`;
const k = (key: string) => M[`trial.${key}`]!;

describe.each<PackRun>(["launch", "fixture"])("under the %s packs", (run) => {
  test("before serving, says why, links to the report and offers no form", async () => {
    serveMeeting(run, { meeting: null });
    server.use(http.get("/v1/cases/:caseId/expert-meetings", () => json({ meetings: [], served: false })));
    renderAt(url);
    expect(await screen.findByText(k("meeting.error.not_served"))).toBeInTheDocument();
    expect(screen.getByRole("link", { name: k("go_to_report") })).toHaveAttribute("href", `/cases/${CASE}/report`);
    expect(screen.queryByLabelText(k("meeting.type"))).toBeNull();
  });
});
