// Screen 09, Reading: the page, "I've read this page" as the one main action, and (only after the read is
// recorded) the suggestions with the exact words highlighted. Runs under both pack sets.
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { forgetPages } from "../../foundation/lib/pageImageCache";
import type { Schemas } from "../../foundation/platform-client";
import { fixturePack, launchPack } from "../../test/fixtures";
import { axeViolations, renderAt } from "../../test/render";
import { CASE_ID, fact, factId } from "./testData";
import { keysOn, mockReader, QUESTION_1, QUESTION_2 } from "./testing";
import "./index";

beforeEach(() => {
  forgetPages();
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:page"), revokeObjectURL: vi.fn() }));
});

const PATH = `/cases/${CASE_ID}/read/118`;

test("Set date on timeline prefills from the Date row (DMY, e.g. 31.12.93)", async () => {
  mockReader(launchPack, {
    alreadyRead: true,
    facts: [
      fact(1, {
        status: "verified",
        event_date: null,
        fields: { date: "31.12.93", plan: "Microgynon cont 6/12" },
        value: "31.12.93 -Pitt Pill check",
      }),
    ],
  });
  const { user } = renderAt(PATH);
  const c = await screen.findByRole("article", { name: /Pitt Pill/ });
  await user.click(within(c).getByRole("button", { name: "More for this fact" }));
  await user.click(within(c).getByRole("button", { name: "Set date on timeline" }));
  expect(within(c).getByLabelText("Date on timeline")).toHaveValue("1993-12-31");
});

describe.each([
  { name: "launch packs", pack: launchPack },
  { name: "fixture packs", pack: fixturePack },
])("Reading under the $name", ({ pack }: { pack: Schemas["CasePack"] }) => {
  test("an unread page shows the page, the period banner, progress and one main action, and asks for no suggestions", async () => {
    const api = mockReader(pack);
    const { container } = renderAt(PATH);
    expect(await screen.findByRole("button", { name: "I've read this page" })).toBeVisible();
    await waitFor(() => expect(screen.getByRole("img", { name: "Page 118" })).toHaveAttribute("src", expect.stringMatching(/^blob:/)));
    expect(screen.getByText(/You're in the period in question/)).toBeVisible();
    expect(await screen.findByText("3 of 10 read")).toBeVisible();
    expect(screen.getByText(/When you've read it, our suggestions appear here\./)).toBeVisible();
    expect(screen.queryByRole("article")).not.toBeInTheDocument();
    expect(api.factRequests).toBe(0);
    expect(await axeViolations(container)).toEqual([]);
  });

  test("I've read this page records the seconds, then shows the suggestions with their words highlighted", async () => {
    const api = mockReader(pack);
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: "I've read this page" }));
    expect(await screen.findByRole("article", { name: /Dr P consultation 15 May 2024/ })).toBeVisible();
    expect(api.reads).toHaveLength(1);
    expect(api.reads[0]!.page).toBe(118);
    expect(typeof api.reads[0]!.body.dwell_seconds).toBe("number");
    expect(api.factRequests).toBeGreaterThan(0);
    const box = screen.getByTestId(`highlight-${factId(1)}`);
    expect(box.style.left).toBe("6%");
    expect(box.style.top).toBe("20%");
    expect(box.style.width).toBe("50%");
    expect(box.style.height).toBeTruthy();
    expect(screen.getByRole("button", { name: "Next page" })).toBeVisible();
  });

  test("a page that is already read shows its suggestions straight away", async () => {
    mockReader(pack, { alreadyRead: true });
    renderAt(PATH);
    expect(await screen.findByRole("article", { name: /Dr P consultation/ })).toBeVisible();
    expect(screen.getByText("0 of 2 checked")).toBeVisible();
    expect(screen.queryByRole("button", { name: "I've read this page" })).not.toBeInTheDocument();
  });

  test("a page the server says is not read shows the button, and reading it takes the button away", async () => {
    const api = mockReader(pack); // a page read before the upgrade and owed again answers `read: false`
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: "I've read this page" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "I've read this page" })).not.toBeInTheDocument());
    expect(api.reads).toHaveLength(1);
  });

  test("a 423 from the server shows no suggestions", async () => {
    const api = mockReader(pack, { pageSaysRead: true }); // the page says read, the server's blind-read record disagrees
    renderAt(PATH);
    await waitFor(() => expect(api.factRequests).toBeGreaterThan(0));
    expect(screen.queryByRole("article")).not.toBeInTheDocument();
    expect(screen.getByText(/When you've read it, our suggestions appear here\./)).toBeVisible();
  });

  test("Correct sends the version it loaded in If-Match", async () => {
    const api = mockReader(pack, { alreadyRead: true });
    const { user } = renderAt(PATH);
    const c = await screen.findByRole("article", { name: /Dr P consultation/ });
    await user.click(within(c).getByRole("button", { name: "Correct" }));
    await waitFor(() => expect(api.verifies).toHaveLength(1));
    expect(api.verifies[0]).toMatchObject({ id: factId(1), ifMatch: '"1"', body: { action: "correct" } });
    await user.click(screen.getByRole("button", { name: /Dr P consultation/ }));
    expect(screen.getByText("Checked by you")).toBeVisible();
  });

  test("Not right asks why first, sends the short reason on Mark as not right, and Undo takes it back without checking it", async () => {
    const api = mockReader(pack, { alreadyRead: true });
    const { user } = renderAt(PATH);
    const c = await screen.findByRole("article", { name: /Dr P consultation/ });
    expect(within(c).queryByLabelText("Why not? (optional)")).toBeNull();
    await user.click(within(c).getByRole("button", { name: "Not right" }));
    expect(api.verifies).toHaveLength(0);
    await user.type(within(c).getByLabelText("Why not? (optional)"), "wrong day");
    await user.click(within(c).getByRole("button", { name: "Mark as not right" }));
    await waitFor(() => expect(api.verifies).toHaveLength(1));
    expect(api.verifies[0]!.body).toEqual({ action: "not_right", reason: "wrong day" });
    await user.click(screen.getByRole("button", { name: /Dr P consultation/ }));
    const rejected = await screen.findByRole("button", { name: "Undo" });
    expect(rejected).toBeVisible();
    await user.click(rejected);
    await waitFor(() => expect(api.undos).toEqual([{ id: factId(1), ifMatch: '"2"' }]));
    expect(api.verifies).toHaveLength(1); // nothing was sent as a check
    expect(await within(await screen.findByRole("article", { name: /Dr P consultation/ })).findByRole("button", { name: "Correct" })).toBeVisible();
  });

  test("Change a detail sends the new value with the cited words", async () => {
    const api = mockReader(pack, { alreadyRead: true });
    const { user } = renderAt(PATH);
    const c = await screen.findByRole("article", { name: /Dr P consultation/ });
    await user.click(within(c).getByRole("button", { name: "Change a detail" }));
    const input = within(c).getByLabelText("The right words");
    await user.clear(input);
    await user.type(input, "Dr P visit");
    await user.click(within(c).getByRole("button", { name: "Save change" }));
    await waitFor(() => expect(api.verifies).toHaveLength(1));
    expect(api.verifies[0]).toMatchObject({ ifMatch: '"1"', body: { action: "edit", new_value: "Dr P visit", word_ids: ["p118w1a", "p118w1b"] } });
  });

  test("words that are not on the page are refused in plain words (422)", async () => {
    const api = mockReader(pack, { alreadyRead: true });
    api.verifyStatus = 422;
    api.verifyCode = "not_in_page";
    const { user } = renderAt(PATH);
    const c = await screen.findByRole("article", { name: /Dr P consultation/ });
    await user.click(within(c).getByRole("button", { name: "Change a detail" }));
    await user.type(within(c).getByLabelText("The right words"), " x");
    await user.click(within(c).getByRole("button", { name: "Save change" }));
    expect(await screen.findByText("That isn't in the words on this page.")).toBeVisible();
  });

  test("a stale version (412) reloads the suggestions and says so", async () => {
    const api = mockReader(pack, { alreadyRead: true });
    api.verifyStatus = 412;
    api.verifyCode = "stale";
    const { user } = renderAt(PATH);
    const c = await screen.findByRole("article", { name: /Dr P consultation/ });
    const before = api.factRequests;
    await user.click(within(c).getByRole("button", { name: "Correct" }));
    expect(await screen.findByText(/changed since you opened it/)).toBeVisible();
    await waitFor(() => expect(api.factRequests).toBeGreaterThan(before));
  });

  test("a checked suggestion goes to Points against on a chosen question and side, and can be taken out (U-049)", async () => {
    const api = mockReader(pack, { alreadyRead: true, facts: [fact(1, { status: "verified" }), fact(2)] });
    const { user } = renderAt(PATH);
    await screen.findByRole("article", { name: /Anusol/ });
    await user.click(screen.getByRole("button", { name: /Dr P consultation/ }));
    const c = await screen.findByRole("article", { name: /Dr P consultation/ });
    await user.click(within(c).getByRole("button", { name: "Send to Points against" }));
    const box = await screen.findByRole("dialog", { name: "Send to Points against" });
    expect(api.points).toHaveLength(0);
    const send = within(box).getByRole("button", { name: "Add to Points against" });
    await user.click(send);
    expect(within(box).getByRole("alert")).toHaveTextContent("Choose the question and the side.");
    expect(api.points).toHaveLength(0);
    await user.click(within(box).getByRole("radio", { name: "2. Second question" }));
    const side = pack.point_sides[1]!;
    await user.click(within(box).getByRole("radio", { name: side.label }));
    await user.click(send);
    await waitFor(() => expect(api.points).toEqual([{ fact_id: factId(1), question_id: QUESTION_2, side: side.code }]));
    await waitFor(() => expect(api.flags).toEqual([{ id: factId(1), method: "POST" }]));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await user.click(await within(c).findByRole("button", { name: "Take out of Points against" }));
    await waitFor(() => expect(api.flags[1]).toEqual({ id: factId(1), method: "DELETE" }));
  });

  test("with one question it is already chosen, and a fact that is already a point says so (U-049)", async () => {
    const api = mockReader(pack, { alreadyRead: true, facts: [fact(1, { status: "verified" })], questions: [{ id: QUESTION_1, number: 1, short_title: "Only question" }], pointRefused: { status: 409, code: "already_a_point" } });
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: "Send to Points against" }));
    const box = await screen.findByRole("dialog");
    expect(await within(box).findByRole("radio", { name: "1. Only question" })).toBeChecked();
    await user.click(within(box).getByRole("radio", { name: pack.point_sides[0]!.label }));
    await user.click(within(box).getByRole("button", { name: "Add to Points against" }));
    expect(await screen.findByText("This is already in Points against.")).toBeVisible();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await waitFor(() => expect(api.flags).toEqual([{ id: factId(1), method: "POST" }]));
  });

  test("with no confirmed question the box says so and sends nothing (U-049)", async () => {
    const api = mockReader(pack, { alreadyRead: true, facts: [fact(1, { status: "verified" })], questions: [] });
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: "Send to Points against" }));
    const box = await screen.findByRole("dialog");
    expect(await within(box).findByText("Confirm your questions first, then send this from here.")).toBeVisible();
    expect(within(box).getByRole("link", { name: "Go to your questions" })).toHaveAttribute("href", `/cases/${CASE_ID}/questions`);
    expect(within(box).queryByRole("button", { name: "Add to Points against" })).not.toBeInTheDocument();
    expect(api.points).toHaveLength(0);
  });

  test("keys: R marks read, 1/2/3 act on the focused suggestion, J and K move between pages", async () => {
    keysOn();
    const api = mockReader(pack);
    const { user, router } = renderAt(PATH);
    await screen.findByRole("button", { name: "I've read this page" });
    await user.keyboard("r");
    await screen.findByRole("article", { name: /Dr P consultation/ });
    expect(api.reads).toHaveLength(1);
    await user.keyboard("1");
    await waitFor(() => expect(api.verifies[0]?.body).toEqual({ action: "correct" }));
    await user.keyboard("3");
    expect(await screen.findByLabelText("The right words")).toBeVisible();
    await user.keyboard("{Escape}");
    await user.keyboard("j");
    await waitFor(() => expect(router.state.location.pathname).toBe(`/cases/${CASE_ID}/read/119`));
    await user.keyboard("k");
    await waitFor(() => expect(router.state.location.pathname).toBe(`/cases/${CASE_ID}/read/118`));
  });

  test("on the last page, Next and J go no further", async () => {
    mockReader(pack, { alreadyRead: true, lastPage: 118 });
    const { user, router } = renderAt(PATH);
    await screen.findByRole("article", { name: /Dr P consultation/ });
    await waitFor(() => expect(screen.getByRole("button", { name: "Next page" })).toBeDisabled());
    await user.keyboard("j");
    await new Promise((r) => setTimeout(r, 50));
    expect(router.state.location.pathname).toBe(PATH);
  });

  test("?fact= in the URL focuses that suggestion after the page loads", async () => {
    const second = factId(2);
    mockReader(pack, { alreadyRead: true, facts: [fact(1), fact(2, { value: "Anusol HC suppositories" })] });
    renderAt(`/cases/${CASE_ID}/read/118?fact=${second}`);
    const c = await screen.findByRole("article", { name: /Anusol HC/ });
    expect(c.className).toContain("rd-card--focus");
  });

  test("a checked suggestion offers only what the server allows, by button and by key", async () => {
    const api = mockReader(pack, { alreadyRead: true, facts: [fact(1, { status: "verified" }), fact(2, { status: "rejected" })] });
    const { user } = renderAt(PATH);
    const checked = await screen.findByRole("article", { name: /Dr P consultation/ });
    expect(within(checked).queryByRole("button", { name: "Correct" })).not.toBeInTheDocument();
    // A checked fact can still be changed (the server refuses one in a served report: ReaderEditChecked.test.tsx).
    expect(within(checked).getByRole("button", { name: "Change a detail" })).toBeVisible();
    expect(within(checked).getByRole("button", { name: "Not right" })).toBeVisible();
    fireEvent.click(checked);
    await user.keyboard("1");
    await user.click(screen.getByRole("button", { name: /Anusol HC/ }));
    const rejected = await screen.findByRole("article", { name: /Anusol/ });
    await user.keyboard("1");
    await user.keyboard("2");
    await user.keyboard("3");
    expect(within(rejected).queryByLabelText("The right words")).not.toBeInTheDocument();
    await new Promise((r) => setTimeout(r, 50));
    expect(api.verifies).toHaveLength(0);
  });

  test("a fact to check again after the page was read again says Please check, not Points against, and Correct checks it", async () => {
    const api = mockReader(pack, { alreadyRead: true, facts: [fact(1, { status: "verified", needs_recheck: true })] });
    const { user } = renderAt(PATH);
    const c = await screen.findByRole("article", { name: /Dr P consultation/ });
    expect(within(c).getByText("Please check")).toBeVisible();
    expect(within(c).queryByText("In Points against")).not.toBeInTheDocument();
    expect(within(c).getByRole("button", { name: "Send to Points against" })).toBeVisible();
    await user.click(within(c).getByRole("button", { name: "Correct" }));
    await waitFor(() => expect(api.verifies[0]?.body).toEqual({ action: "correct" }));
    expect(await screen.findByText("Checked by you")).toBeVisible();
  });

  test("keys are ignored while typing in a box", async () => {
    keysOn();
    const api = mockReader(pack, { alreadyRead: true });
    const { user, router } = renderAt(PATH);
    const c = await screen.findByRole("article", { name: /Dr P consultation/ });
    await user.click(within(c).getByRole("button", { name: "Not right" }));
    await user.click(within(c).getByLabelText("Why not? (optional)"));
    await user.keyboard("jk12r");
    expect(api.verifies).toHaveLength(0);
    expect(router.state.location.pathname).toBe(PATH);
    fireEvent.keyDown(document.body, { key: "1" });
    await waitFor(() => expect(api.verifies).toHaveLength(1));
  });

  test("every action has a button, and a link to the pages we couldn't read", async () => {
    mockReader(pack, { alreadyRead: true });
    renderAt(PATH);
    const c = await screen.findByRole("article", { name: /Dr P consultation/ });
    for (const name of ["Correct", "Not right", "Change a detail"]) expect(within(c).getByRole("button", { name })).toBeVisible();
    expect(screen.getByRole("separator", { name: /Drag to give more room/ })).toBeVisible();
    expect(screen.getByRole("button", { name: "Previous page" })).toBeVisible();
    expect(await screen.findByRole("link", { name: /3 pages we couldn't read/ })).toHaveAttribute("href", `/cases/${CASE_ID}/read/couldnt-read`);
  });

  test("without a page number it opens the first page not yet read", async () => {
    mockReader(pack, { page: 77 });
    const { router } = renderAt(`/cases/${CASE_ID}/read`);
    await waitFor(() => expect(router.state.location.pathname).toBe(`/cases/${CASE_ID}/read/77`));
  });

  test("with several suggestions, choosing a row changes focus and only one full card is shown", async () => {
    mockReader(pack, { alreadyRead: true });
    const { user } = renderAt(PATH);
    expect(await screen.findByRole("article", { name: /Dr P consultation/ })).toBeVisible();
    expect(screen.queryByRole("article", { name: /Anusol/ })).not.toBeInTheDocument();
    await user.click(screen.getAllByRole("button", { name: /Anusol/ }).find((b) => b.classList.contains("rd-row__head"))!);
    expect(await screen.findByRole("article", { name: /Anusol/ })).toBeVisible();
    expect(screen.queryByRole("article", { name: /Dr P consultation/ })).not.toBeInTheDocument();
    expect(screen.getByTestId(`highlight-${factId(2)}`)).toHaveClass("rd-mark--focus");
  });

  test("Change a detail can fix one field without changing the headline", async () => {
    const api = mockReader(pack, {
      alreadyRead: true,
      facts: [fact(1, { fields: { date: "2024-05-15", plan: "Pandemia workup" } })],
    });
    const { user } = renderAt(PATH);
    const c = await screen.findByRole("article", { name: /Dr P consultation/ });
    await user.click(within(c).getByRole("button", { name: "Change a detail" }));
    const plan = within(c).getByLabelText("Plan");
    await user.clear(plan);
    await user.type(plan, "Anaemia workup");
    await user.click(within(c).getByRole("button", { name: "Save change" }));
    await waitFor(() => expect(api.verifies).toHaveLength(1));
    expect(api.verifies[0]!.body).toEqual({ action: "edit", fields: { date: "2024-05-15", plan: "Anaemia workup" } });
    expect(api.verifies[0]!.body).not.toHaveProperty("new_value");
  });

  test("the progress figure is the server's count, not worked out on the screen", async () => {
    mockReader(pack, { alreadyRead: true, facts: [fact(1), fact(2)], counts: { done: 5, total: 9 } });
    renderAt(PATH);
    expect(await screen.findByText("5 of 9 checked")).toBeVisible();
  });

  test("a suggestion marked not right has no highlight, because the server leaves it out", async () => {
    mockReader(pack, { alreadyRead: true, facts: [fact(1), fact(2, { status: "rejected" })] });
    renderAt(PATH);
    await screen.findByTestId(`highlight-${factId(1)}`);
    expect(screen.queryByTestId(`highlight-${factId(2)}`)).not.toBeInTheDocument();
  });

});
