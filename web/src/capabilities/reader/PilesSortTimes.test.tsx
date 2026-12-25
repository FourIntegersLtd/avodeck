// Screen 9c, audit row FR-18: while the records are being sorted the screen says since when, never how long it will
// take; once they are sorted again it says how many entries are in another group than before.
import { screen, within } from "@testing-library/react";
import { expect, test } from "vitest";
import { http, json, server } from "../../test/api";
import { renderAt } from "../../test/render";
import { formatMoment } from "../../foundation/i18n/dates";
import { mockOrder, orderEntry } from "./readingOrderMock";
import { CASE_ID } from "./testData";
import "./index";

const ASKED = "2027-02-19T09:05:00Z";
const BEGAN = "2027-02-19T09:20:00Z";
const WAIT = /We're putting your records in reading order/;

function sorting(process: () => Response) {
  mockOrder([], { status: "scoring" });
  server.use(http.get(`/v1/cases/${CASE_ID}/process`, process));
  renderAt(`/cases/${CASE_ID}/read/reading-order`);
}

function sorted(moved?: { earlier: number; later: number; core_joined: number; core_left: number; added: number }) {
  mockOrder([orderEntry(11)]);
  const searches = [{ route: "words", status: "ran", considered: 1, raised: 0, not_covered: 0 }];
  server.use(http.get(`/v1/cases/${CASE_ID}/focus/searches`, () => json({ focus_version: 2, searches, ...(moved ? { moved } : {}) })));
  renderAt(`/cases/${CASE_ID}/read/reading-order`);
}

test("a sort under way says when it started", async () => {
  sorting(() => json({ job: null, sort: { queued_at: ASKED, started_at: BEGAN } }));
  expect(await screen.findByText(`It started on ${formatMoment(BEGAN, "en-GB")}. The time it takes depends on how many records there are.`)).toBeInTheDocument();
  expect(screen.getByText(WAIT)).toBeInTheDocument();
});

test("a sort that waits behind other work says so, and since when", async () => {
  sorting(() => json({ job: null, sort: { queued_at: ASKED, started_at: null } }));
  expect(await screen.findByText(`It has been waiting since ${formatMoment(ASKED, "en-GB")} and starts when other work is done.`)).toBeInTheDocument();
});

test("when the times cannot be loaded, only the wait is said", async () => {
  sorting(() => json({ code: "internal" }, 500));
  expect(await screen.findByText(WAIT)).toBeInTheDocument();
  expect(screen.queryByText(/It started on|waiting since/)).not.toBeInTheDocument();
});

test("after a new sort the screen says how many entries moved each way", async () => {
  sorted({ earlier: 3, later: 1, core_joined: 0, core_left: 0, added: 0 });
  const section = await screen.findByRole("region", { name: "How the searches went" });
  expect(within(section).getByText("4 entries have moved to another group since the last sort: 3 to an earlier group, 1 to a later group. Each one now counts in the group it moved to, and no longer in the group it left.")).toBeInTheDocument();
  expect(within(section).queryByText(/Must read in full/)).not.toBeInTheDocument();
});

// QA 25 Dec, WRONG-011: "1 entry moved" beside two changed counts read as a mistake.
test("one entry moved says what that did to the counts, never how many changed", async () => {
  sorted({ earlier: 1, later: 0, core_joined: 0, core_left: 0, added: 0 });
  expect(await screen.findByText("1 entry has moved to another group since the last sort: 1 to an earlier group, 0 to a later group. It now counts in the group it moved to, and no longer in the group it left.")).toBeInTheDocument();
});

test("a move and a change to Must read in full are both said", async () => {
  sorted({ earlier: 1, later: 0, core_joined: 1, core_left: 0, added: 0 });
  expect(await screen.findByText(/^1 entry has moved to another group/)).toBeInTheDocument();
  expect(screen.getByText('1 entry was added to "Must read in full" since the last sort. It also counts in one of the other groups.')).toBeInTheDocument();
  expect(screen.queryByText(/taken off/)).not.toBeInTheDocument();
});

test("entries added to and taken off Must read in full are said apart from the moves", async () => {
  sorted({ earlier: 0, later: 0, core_joined: 2, core_left: 1, added: 0 });
  expect(await screen.findByText('2 entries were added to "Must read in full" since the last sort. They also count in the other groups.')).toBeInTheDocument();
  expect(screen.getByText('1 entry was taken off "Must read in full" since the last sort. It still counts in one of the other groups.')).toBeInTheDocument();
  expect(screen.queryByText(/No entry has moved/)).not.toBeInTheDocument();
});

test("entries the last sort did not have are said, not called moved", async () => {
  sorted({ earlier: 0, later: 0, core_joined: 0, core_left: 0, added: 1 });
  expect(await screen.findByText("1 entry was not in the last sort. It is counted in its group now.")).toBeInTheDocument();
  expect(screen.queryByText(/moved/)).not.toBeInTheDocument();
});

test("a new sort that moved nothing says so", async () => {
  sorted({ earlier: 0, later: 0, core_joined: 0, core_left: 0, added: 0 });
  expect(await screen.findByText("No entry has moved to another group since the last sort.")).toBeInTheDocument();
});

test("a first sort says nothing of a move", async () => {
  sorted();
  await screen.findByRole("region", { name: "How the searches went" });
  expect(screen.queryByText(/since the last sort/)).not.toBeInTheDocument();
});
