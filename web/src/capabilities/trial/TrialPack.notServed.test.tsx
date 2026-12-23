// U-012: before the report is served the trial pack cannot be made, so the screen says what has to happen
// first and offers no button that the server would refuse.
import { screen } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { renderAt } from "../../test/render";
import { CASE, servePack, settingsOut, type PackRun } from "./testing";
import { TRIAL_MESSAGES as M } from "./words";

const url = `/cases/${CASE}/trial-pack`;
const k = (key: string) => M[`trial.${key}`]!;
const latest = (served: boolean) => ({ latest: { pack: null, settings: settingsOut(), served } as never });

describe.each<PackRun>(["launch", "fixture"])("under the %s packs", (run) => {
  test("before serving, says to serve first, links to the report and offers no pack, note check or copy", async () => {
    servePack(run, latest(false));
    renderAt(url);
    expect(await screen.findByText(k("pack.error.not_served"))).toBeInTheDocument();
    expect(screen.getByRole("link", { name: k("go_to_report") })).toHaveAttribute("href", `/cases/${CASE}/report`);
    expect(screen.queryByRole("button", { name: k("pack.build") })).toBeNull();
    expect(screen.queryByRole("button", { name: k("pack.check.open") })).toBeNull();
    expect(screen.queryByRole("button", { name: k("pack.offline.show") })).toBeNull();
  });

  test("once served, offers to make the pack", async () => {
    servePack(run, latest(true));
    renderAt(url);
    expect(await screen.findByRole("button", { name: k("pack.build") })).toBeEnabled();
    expect(screen.queryByText(k("pack.error.not_served"))).toBeNull();
  });
});
