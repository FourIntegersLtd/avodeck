// S17 with the page manifest (ADR 0050): what still stops a signature, in plain words with a link to each page, and a
// signature refused because the records changed sends the person back to the check and says why.
import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { apiError, http, server } from "../../test/api";
import { CASE_A } from "../../test/fixtures";
import { axeViolations, renderAt } from "../../test/render";
import { launchWords } from "../setup/testing";
import { finalCheck, serve, type PackRun } from "./testing";
import { REPORT_MESSAGES as M } from "./words";

type Open = NonNullable<ReturnType<typeof finalCheck>["processing"]>["open"];

const url = `/cases/${CASE_A}/final-check`;
const SUBMIT = /^Sign and send to the /;

describe.each<PackRun>(["launch", "fixture"])("under the %s packs", (run) => {
  test("lists what is still open, each page a link, and passes axe", async () => {
    const open: Open = [
      { code: "processing_incomplete", count: 0, pages: [] },
      { code: "failed_page_unchecked", count: 2, pages: [7, 9] },
      { code: "open_conflict", count: 1, pages: [12] },
    ];
    serve(run, { check: finalCheck({ ready: false, processing: { revision: 4, open } }) });
    const { container } = renderAt(url);
    const list = await screen.findByRole("list", { name: M["report.check.open_title"]! });
    expect(within(list).getByText(M["report.check.open.processing_incomplete"]!)).toBeInTheDocument();
    expect(within(list).getByText(M["report.check.open.failed_page_unchecked"]!)).toBeInTheDocument();
    for (const page of [7, 9, 12]) {
      expect(within(list).getByRole("link", { name: `Page ${page}` })).toHaveAttribute("href", expect.stringContaining(`/cases/${CASE_A}/`));
    }
    expect(screen.queryByRole("button", { name: SUBMIT })).toBeNull();
    if (run === "fixture") expect(document.body.textContent).not.toMatch(launchWords());
    expect(await axeViolations(container)).toEqual([]);
  });
});

test("with nothing open, no list is shown and signing is offered", async () => {
  serve("launch", { check: finalCheck({ processing: { revision: 4, open: [] } }) });
  renderAt(url);
  expect(await screen.findByRole("button", { name: SUBMIT })).toBeInTheDocument();
  expect(screen.queryByRole("list", { name: M["report.check.open_title"]! })).toBeNull();
});

test.each(["processing_changed", "not_signable"] as const)("a 409 %s at signing goes back to the final check and says why", async (code) => {
  serve("launch", { check: finalCheck({ processing: { revision: 4, open: [] } }) });
  let looked = 0;
  server.use(
    http.get("/v1/cases/:caseId/report/final-check/latest", () => {
      looked += 1;
      const open: Open = looked > 1 ? [{ code: "open_conflict", count: 1, pages: [3] }] : [];
      return Response.json(finalCheck({ ready: looked === 1, processing: { revision: 3 + looked, open } }));
    }),
    http.post("/v1/cases/:caseId/report/sign", () => apiError(409, code)),
  );
  const { user } = renderAt(url);
  await user.click(await screen.findByRole("checkbox", { name: /^I have read the whole report/ }));
  await user.click(screen.getByRole("button", { name: SUBMIT }));
  expect(await screen.findByText(M[`report.sign.error.${code}`]!)).toBeInTheDocument();
  await waitFor(() => expect(screen.queryByRole("button", { name: SUBMIT })).toBeNull());
  expect(screen.getByRole("list", { name: M["report.check.open_title"]! })).toBeInTheDocument();
});

test("the reason for a refusal stays while the report is checked again by itself", async () => {
  serve("launch", { check: finalCheck({ processing: { revision: 4, open: [] } }) });
  let looked = 0;
  let asked = 0;
  server.use(
    http.get("/v1/cases/:caseId/report/final-check/latest", () => {
      looked += 1;
      return Response.json(finalCheck({ current: looked === 1, ready: looked === 1, processing: { revision: 3 + looked, open: [] } }));
    }),
    http.post("/v1/cases/:caseId/report/final-check", () => {
      asked += 1;
      return Response.json({ job_id: "77777777-7777-4777-8777-777777777777" }, { status: 202 });
    }),
    http.post("/v1/cases/:caseId/report/sign", () => apiError(409, "processing_changed")),
  );
  const { user } = renderAt(url);
  await user.click(await screen.findByRole("checkbox", { name: /^I have read the whole report/ }));
  await user.click(screen.getByRole("button", { name: SUBMIT }));
  await waitFor(() => expect(asked).toBe(1));
  await screen.findByText(M["report.check.running"]!);
  expect(screen.getByText(M["report.sign.error.processing_changed"]!)).toBeInTheDocument();
});

test("nothing is said to be put right while something is still open", async () => {
  const open: Open = [{ code: "open_conflict", count: 1, pages: [12] }];
  serve("launch", { check: finalCheck({ ready: false, processing: { revision: 4, open } }) });
  renderAt(`/cases/${CASE_A}/sign`);
  await screen.findByRole("list", { name: M["report.check.open_title"]! });
  // the profile answers after the check does
  await new Promise((done) => setTimeout(done, 50));
  expect(screen.queryByText(M["report.sign.missing.check"]!)).toBeNull();
});

test("a long list of open pages shows the first fifty and the true total", async () => {
  const pages = Array.from({ length: 1200 }, (_, n) => n + 1);
  const open: Open = [{ code: "failed_page_unchecked", count: pages.length, pages }];
  serve("launch", { check: finalCheck({ ready: false, processing: { revision: 4, open } }) });
  renderAt(url);
  const list = await screen.findByRole("list", { name: M["report.check.open_title"]! });
  expect(within(list).getAllByRole("link")).toHaveLength(50);
  expect(within(list).getByText(/first 50 of 1,200 pages/)).toBeInTheDocument();
});
