// S06b, the card "Must read in full": how many entries the typed dates mean, shown before Confirm (FR-17). The server
// counts; the browser only shows the numbers, and never holds Confirm back for them.
import { delay } from "msw";
import { act, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { apiError, http, json, server } from "../../test/api";
import { FakeEventSource, liveJob } from "../../test/eventSource";
import { CASE_A } from "../../test/fixtures";
import { axeViolations, renderAt } from "../../test/render";
import { coreCount, flagsOn, inCase, launchWords, nowFocus, type PackRun } from "./testing";

const SET = { start: "2024-01-01", end: "2024-06-30" };
const COUNTED = /^With these dates /;
const FAILED = "We couldn't count the entries for these dates just now. You can still confirm.";

/** The issues screen with the count answering as given; lists the dates it was asked about. */
function shown(answer: (start: string) => Response | Promise<Response>, period: typeof SET | null = SET, run: PackRun = "launch") {
  inCase(run);
  flagsOn("focus_filter");
  nowFocus({ period });
  const asked: string[] = [];
  server.use(
    http.get("/v1/cases/:caseId/focus/core-count", ({ request }) => {
      const query = new URL(request.url).searchParams;
      asked.push(`${query.get("start")} ${query.get("end")}`);
      return answer(query.get("start")!);
    }),
  );
  return { asked, ...renderAt(`/cases/${CASE_A}/issues`) };
}
const counting = (over: Parameters<typeof coreCount>[0]) => () => json(coreCount(over));
const card = () => screen.findByRole("form", { name: "Must read in full" });

describe.each<PackRun>(["launch", "fixture"])("under the %s packs", (run) => {
  test("the saved dates show how many entries must be read in full, and why, and pass axe", async () => {
    const { container } = shown(counting({ total: 1957, period: 1900, undated: 40, kind: 12, source: 5 }), SET, run);
    const form = await card();
    expect(
      await within(form).findByText(
        "With these dates you must read 1,957 entries in full: 1,900 dated in that time, 40 with no date, 12 of a kind that is always read in full and 5 from a source that is always read in full.",
      ),
    ).toBeInTheDocument();
    expect(form.textContent).not.toMatch(/relevan|score|%|period|haven't found|could not be listed/i);
    if (run === "fixture") expect(document.body.textContent).not.toMatch(launchWords());
    expect(await axeViolations(container)).toEqual([]);
  });
});

test.each([
  ["one entry", { total: 1, undated: 1 }, "With these dates you must read 1 entry in full: 1 with no date."],
  ["no entry", {}, "With these dates there are no entries you must read in full."],
])("%s is said plainly, with no line for what there is none of", async (_, over, words) => {
  shown(counting({ total: 0, period: 0, undated: 0, ...over }));
  expect(await within(await card()).findByText(words)).toBeInTheDocument();
});

test.each([
  [1, "You must also read 1 page whose entries could not be listed."],
  [3, "You must also read 3 pages whose entries could not be listed."],
])("%i pages whose entries could not be listed are said as well", async (pages_not_listed, words) => {
  shown(counting({ pages_not_listed }));
  expect(await within(await card()).findByText(words)).toBeInTheDocument();
});

test("while entries are still being found it says the number may go up", async () => {
  shown(counting({ total: 2, period: 2, undated: 0, all_found: false }));
  const form = await card();
  expect(await within(form).findByText("With these dates you must read 2 entries in full: 2 dated in that time.")).toBeInTheDocument();
  expect(within(form).getByText("We haven't found all the entries in your records yet, so this number may go up.")).toBeInTheDocument();
});

test("before any entry is found it does not say there are none", async () => {
  shown(counting({ total: 0, period: 0, undated: 0, all_found: false }));
  const form = await card();
  expect(await within(form).findByText("We can't say yet how many entries you must read in full. We haven't found the entries in your records yet.")).toBeInTheDocument();
  expect(within(form).queryByText(COUNTED)).not.toBeInTheDocument();
});

test("changing a day takes the old number away at once and asks once, when typing stops", async () => {
  const { asked, user } = shown((start) => json(coreCount(start === SET.start ? { total: 9, period: 9, undated: 0 } : { total: 4, period: 4, undated: 0 })));
  const form = await card();
  await within(form).findByText(/you must read 9 entries/);
  for (const day of ["2024-02-01", "2024-03-01", "2024-04-01"]) {
    await user.clear(within(form).getByLabelText("First day"));
    await user.type(within(form).getByLabelText("First day"), day);
    expect(within(form).queryByText(COUNTED)).not.toBeInTheDocument();
  }
  expect(await within(form).findByText(/you must read 4 entries/)).toBeInTheDocument();
  expect(asked).toEqual(["2024-01-01 2024-06-30", "2024-04-01 2024-06-30"]);
});

test.each([
  ["while entries are still being found", false],
  ["once all were found, as when a date is corrected", true],
])("the number is counted again when a job on the records ends, %s", async (_, all_found) => {
  let total = 9;
  shown(() => json(coreCount({ total, period: total, undated: 0, all_found })));
  const form = await card();
  await within(form).findByText(/you must read 9 entries/);
  await waitFor(() => expect(FakeEventSource.open()).toHaveLength(1));
  const emit = (status: string) => act(() => FakeEventSource.open()[0]!.emitJobs([liveJob({ id: "d1", kind: "normalise_dates", status })]));
  emit("running");
  await delay(100); // the count made when the stream opens has come back with the old number
  total = 12;
  emit("done");
  expect(await within(form).findByText(/you must read 12 entries/, {}, { timeout: 4000 })).toBeInTheDocument();
});

test("a slow answer for the old dates never replaces the number for the new ones", async () => {
  let oldAnswered = false;
  const { user } = shown(async (start) => {
    if (start !== SET.start) return json(coreCount({ total: 4, period: 4, undated: 0 }));
    await delay(1500);
    oldAnswered = true;
    return json(coreCount({ total: 9, period: 9, undated: 0 }));
  });
  const form = await card();
  await user.clear(within(form).getByLabelText("First day"));
  await user.type(within(form).getByLabelText("First day"), "2024-04-01");
  await within(form).findByText(/you must read 4 entries/);
  expect(oldAnswered).toBe(false); // the old dates are still being counted
  await waitFor(() => expect(oldAnswered).toBe(true), { timeout: 3000 });
  await delay(100);
  expect(within(form).getByText(/you must read 4 entries/)).toBeInTheDocument();
  expect(within(form).queryByText(/you must read 9 entries/)).not.toBeInTheDocument();
});

test("nothing is asked or shown with a day missing or the days in the wrong order", async () => {
  const { asked, user } = shown(counting({}), null);
  const form = await card();
  await user.type(within(form).getByLabelText("First day"), "2024-06-30");
  await delay(600);
  await user.type(within(form).getByLabelText("Last day"), "2024-01-01");
  await delay(600);
  expect(asked).toEqual([]);
  expect(within(form).queryByText(COUNTED)).not.toBeInTheDocument();
});

test("a count that fails is said plainly, with no number", async () => {
  shown(() => apiError(500, "server_error"));
  const form = await card();
  expect(await within(form).findByText(FAILED)).toBeInTheDocument();
  expect(within(form).queryByText(COUNTED)).not.toBeInTheDocument();
});

test("a last day still to come is said to be that", async () => {
  shown(() => apiError(422, "invalid"));
  expect(await within(await card()).findByText("The last day can't be in the future. It must be a day that has already happened.")).toBeInTheDocument();
});

test("Confirm does not wait for a count that never comes, and nothing is shown for it", async () => {
  const { user } = shown(async () => {
    await delay("infinite");
    return json({});
  });
  let confirmed = false;
  server.use(
    http.post("/v1/cases/:caseId/focus/confirm", () => {
      confirmed = true;
      return json({ version: 1, issues: 1, words: 2, changed: true, scoring_queued: true });
    }),
  );
  const form = await card();
  expect(form.textContent).not.toMatch(/With these dates|\b0\b|couldn't count/);
  await user.click(screen.getByRole("button", { name: "Confirm issues" }));
  await waitFor(() => expect(confirmed).toBe(true));
});
