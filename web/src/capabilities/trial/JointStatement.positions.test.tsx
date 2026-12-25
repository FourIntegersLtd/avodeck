// Where your positions come from: the screen says "your served report" only when there is one and the
// positions were filled in from it. A meeting can outlast its served report (a served report can be
// withdrawn), and the agenda can have been read while nothing was served; those positions stay blank.
import { screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test } from "vitest";
import { apiError, http, json, server } from "../../test/api";
import { renderAt } from "../../test/render";
import { CASE, CASE_A, EXPERT_ACTIONS, inCase, item, meetingOut, serveMeeting, type PackRun } from "./testing";
import { TRIAL_MESSAGES as M } from "./words";

const url = `/cases/${CASE}/joint-statement`;
const k = (key: string) => M[`trial.${key}`]!;
const FROM_SERVED = /come from your served report/;
const NOT_SERVED = /There is no served report on this case, so we can't fill in your positions\. Type them in yourself\./;
const LEFT_BLANK = /Some of your positions are blank\. Type them in yourself\./;
const DATE = /Discussion on 12 February 2027\./;

const blank = { own_position: null, deviation: null, deviation_reason: null, served_paragraphs: [], served_text: null, pages: [] };
const noAgenda = { items: [], agenda_versions: [] };
const page = () => document.body.textContent ?? "";

describe.each<PackRun>(["launch", "fixture"])("under the %s packs", (run) => {
  describe("setting it up", () => {
    test("once served, says the positions come from the served report", async () => {
      serveMeeting(run, { meeting: null });
      renderAt(url);
      expect(await screen.findByText(FROM_SERVED)).toBeInTheDocument();
      expect(screen.getByLabelText(k("meeting.type"))).toBeInTheDocument();
    });

    test("before serving, never says so and asks for the report first", async () => {
      serveMeeting(run, { meeting: null, served: false });
      renderAt(url);
      expect(await screen.findByText(k("meeting.error.not_served"))).toBeInTheDocument();
      expect(page()).not.toMatch(FROM_SERVED);
    });
  });

  describe("the questions", () => {
    test("once served, says the positions come from the served report", async () => {
      serveMeeting(run);
      renderAt(url);
      expect(await screen.findByText(FROM_SERVED)).toHaveTextContent(DATE);
      expect(page()).not.toMatch(NOT_SERVED);
    });

    test("with nothing served, says the positions are yours to type in", async () => {
      serveMeeting(run, { served: false, meeting: meetingOut({ items: [item(1, blank)] }) });
      renderAt(url);
      expect(await screen.findByText(NOT_SERVED)).toHaveTextContent(DATE);
      expect(page()).not.toMatch(FROM_SERVED);
    });
  });
});

test("served after the agenda was read, the positions left blank are not said to come from the report", async () => {
  // One already typed in: it did not come from the report either.
  serveMeeting("launch", { meeting: meetingOut({ items: [item(1, blank), item(2, { ...blank, own_position: "Zz typed in" })] }) });
  renderAt(url);
  expect(await screen.findByText(LEFT_BLANK)).toHaveTextContent(DATE);
  expect(page()).not.toMatch(FROM_SERVED);
});

test("a newer served version does not disown positions filled in from the earlier one", async () => {
  serveMeeting("launch", { meeting: meetingOut({ items: [item(2, { served_paragraphs: [], served_text: null, pages: [] })] }) });
  renderAt(url);
  expect(await screen.findByText(FROM_SERVED)).toBeInTheDocument();
});

test("a signed statement with nothing served now asks for nothing to be typed", async () => {
  serveMeeting("launch", { served: false, meeting: meetingOut({ status: "signed", signed_sha256: "f".repeat(64) }) });
  renderAt(url);
  expect(await screen.findByText(DATE)).toBeInTheDocument();
  expect(page()).not.toMatch(FROM_SERVED);
  expect(page()).not.toMatch(NOT_SERVED);
});

describe("before the agenda", () => {
  test("once served, promises each question with your position", async () => {
    serveMeeting("launch", { meeting: meetingOut(noAgenda) });
    renderAt(url);
    expect(await screen.findByText(k("meeting.agenda.none"))).toBeInTheDocument();
  });

  test("with nothing served, says the positions will be blank and how to have them filled in", async () => {
    serveMeeting("launch", { served: false, meeting: meetingOut(noAgenda) });
    renderAt(url);
    expect(
      await screen.findByText("No agenda yet. If you add it now, your positions will be blank. To have us fill them in from your report, serve the report before you add the agenda."),
    ).toBeInTheDocument();
    expect(screen.queryByText(k("meeting.agenda.none"))).toBeNull();
  });
});

test("a changed position with its report withdrawn speaks of the report you served before", async () => {
  serveMeeting("launch", { served: false, meeting: meetingOut({ items: [item(3, { served_paragraphs: [], served_text: null, pages: [] })] }) });
  server.use(http.post("/v1/cases/:caseId/expert-meetings/:meetingId/prepare", () => apiError(409, "change_note_needed")));
  const { user } = renderAt(url);
  expect(await screen.findByText("This differs from the report you served before.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: k("meeting.prepare") }));
  expect(await screen.findByText("One of your positions differs from the report you served before. Add a note to that question first.")).toBeInTheDocument();
  expect(page()).not.toMatch(/your served report/);
  expect(page()).not.toMatch(NOT_SERVED); // these were filled in, from the report since withdrawn
});

test("if the report stops being served while you fill in the form, the screen says so", async () => {
  serveMeeting("launch", { meeting: null });
  const { user } = renderAt(url);
  await user.type(await screen.findByLabelText(k("meeting.discussion_on")), "2027-02-12");
  server.use(
    http.post("/v1/cases/:caseId/expert-meetings", () => apiError(409, "not_served")),
    http.get("/v1/cases/:caseId/expert-meetings", () => json({ meetings: [], served: false })),
  );
  await user.click(screen.getByRole("button", { name: k("meeting.setup") }));
  expect(await screen.findByRole("link", { name: k("go_to_report") })).toBeInTheDocument();
  expect(page()).not.toMatch(FROM_SERVED);
});

describe("until the server has said whether the report is served", () => {
  let asked: () => void;
  let wasAsked: Promise<void>;
  beforeEach(() => {
    wasAsked = new Promise((resolve) => { asked = resolve; });
  });
  const quiet = () => {
    for (const words of [FROM_SERVED, NOT_SERVED, LEFT_BLANK]) expect(page()).not.toMatch(words);
  };

  test("while loading, says nothing about where the positions come from", async () => {
    serveMeeting("launch", { served: false, meeting: meetingOut({ items: [item(1, blank)] }) });
    let answer = () => {};
    const held = new Promise<void>((resolve) => { answer = resolve; });
    server.use(http.get("/v1/cases/:caseId/expert-meetings", async () => { asked(); await held; return json({ meetings: [meetingOut()], served: false }); }));
    renderAt(url);
    await wasAsked;
    quiet();
    answer();
    expect(await screen.findByText(NOT_SERVED)).toBeInTheDocument();
  });

  test("if that fails, offers to try again and says nothing about it", async () => {
    serveMeeting("launch");
    server.use(http.get("/v1/cases/:caseId/expert-meetings", () => { asked(); return apiError(404, "not_found"); }));
    renderAt(url);
    await wasAsked;
    await waitFor(() => expect(screen.getByRole("button", { name: /try again/i })).toBeInTheDocument());
    quiet();
  });
});

describe("once every position is there, nothing is left to type in", () => {
  // The server drops the comparison when a position is edited and its paragraphs are not in the latest served version.
  const typed = { ...blank, own_position: "Zz my own words" };
  const dateOnly = async () => {
    expect(await screen.findByText(/^Discussion on 12 February 2027\.$/)).toBeInTheDocument();
    expect(page()).not.toMatch(/Type them in yourself|come from your served report/);
  };

  test("edited after a newer report was served: the date only", async () => {
    serveMeeting("launch", { meeting: meetingOut({ items: [item(1, typed), item(2, typed)] }) });
    renderAt(url);
    await dateOnly();
  });

  test("edited after the served report was withdrawn: the date only", async () => {
    serveMeeting("launch", { served: false, meeting: meetingOut({ items: [item(1, typed), item(2, typed)] }) });
    renderAt(url);
    await dateOnly();
  });

  test("some filled in from the report and one typed in: not all said to come from it", async () => {
    serveMeeting("launch", { meeting: meetingOut({ items: [item(1), item(2, typed)] }) });
    renderAt(url);
    await dateOnly();
  });
});

describe("some positions there and others blank", () => {
  test.each([true, false])("says some are blank (served: %s)", async (served) => {
    serveMeeting("launch", { served, meeting: meetingOut({ items: [item(1), item(2, blank)] }) });
    renderAt(url);
    expect(await screen.findByText(LEFT_BLANK)).toHaveTextContent(DATE);
    expect(page()).not.toMatch(FROM_SERVED);
    expect(page()).not.toMatch(NOT_SERVED);
  });
});

test.each([true, false])("someone who cannot add the agenda is only told there is none yet (served: %s)", async (served) => {
  serveMeeting("launch", { served, meeting: meetingOut(noAgenda) });
  inCase("launch", { id: CASE_A, allowed_actions: EXPERT_ACTIONS.filter((a) => a !== "case.upload") });
  renderAt(url);
  expect(await screen.findByText("No agenda yet.")).toBeInTheDocument();
  expect(page()).not.toMatch(/add it/i);
  expect(screen.queryByLabelText(k("meeting.agenda.add"))).toBeNull();
});
