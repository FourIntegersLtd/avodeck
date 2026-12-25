// S11 The timeline: a ribbon across the whole record with a window the expert moves, a board of lanes from the
// pack where each day's entries share one card, and a side panel that opens any entry without leaving the screen.
// Lanes and their words come from the API (the pack); filters go to the server; 1,500 events draw in under a second.
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, test } from "vitest";
import { http, json, server } from "../../test/api";
import { CASE_A } from "../../test/fixtures";
import { axeViolations, renderAt } from "../../test/render";
import { ROW } from "./boardGeometry";
import { entryHref } from "./shared";
import { splitForTrack } from "./Timeline";
import { TimelineBoard } from "./TimelineBoard";
import { event, FACT_1, FACT_2, inCase, launchWords, overview, Q_2, timeline, type PackRun } from "./testing";

let seenOverviews: URL[] = [];

function serve(body = timeline()) {
  const seen: URL[] = [];
  const overviews: URL[] = [];
  server.use(
    http.get("/v1/cases/:caseId/timeline", ({ request }) => {
      seen.push(new URL(request.url));
      return json(body);
    }),
    http.get("/v1/cases/:caseId/timeline/overview", ({ request }) => {
      overviews.push(new URL(request.url));
      return json(overview());
    }),
  );
  seenOverviews = overviews;
  return seen;
}

/** The board's own requests carry the window; the ribbon's ask for the whole record. */
const openMore = async () => fireEvent.click(await screen.findByRole("button", { name: "More" }));
/** The timeline opens on the whole record (decided 23 Dec, A-11); a test about a window chooses one. */
const choosePeriod = async () => {
  await openMore();
  await screen.findByTestId("timeline-ribbon");
  fireEvent.click(screen.getByRole("button", { name: "Instruction period" }));
};
const boardCalls = (seen: URL[]) => seen.filter((u) => u.searchParams.has("from") || u.searchParams.has("status") || u.searchParams.has("only") || u.searchParams.has("question_id"));

describe.each<PackRun>(["launch", "fixture"])("under the %s packs", (run) => {
  test("the chart shows the lanes in the API's order and words, and passes axe", async () => {
    inCase(run);
    serve();
    const { container } = renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    expect(await screen.findByRole("heading", { level: 2, name: "The timeline" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "See it as a list" })).toBeInTheDocument();
    await screen.findByTestId("timeline-board");
    const lanes = await screen.findAllByRole("region", { name: /^Lane / });
    expect(lanes.map((l) => within(l).getByRole("heading").textContent)).toEqual(["Lane one words", "Lane two words"]);
    if (run === "fixture") expect(document.body.textContent).not.toMatch(launchWords());
    expect(await axeViolations(container)).toEqual([]);
  });

  test("the side panel passes axe", async () => {
    inCase(run);
    serve();
    const { container, user } = renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    await user.click(await screen.findByRole("button", { name: /Consultation · 15 May 2024/ }));
    await screen.findByRole("complementary", { name: "The entry you opened" });
    expect(await axeViolations(container)).toEqual([]);
  });
});

describe("the board", () => {
  test("each entry is a card with its date, words, status and question chips", async () => {
    inCase("launch");
    serve();
    renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    const second = await screen.findByRole("region", { name: "Lane two words" });
    const card = within(second).getByRole("button", { name: /Result · 19 February 2024/ });
    expect(card).toHaveAttribute("data-state", "look");
    expect(within(card).getByText("19 Feb")).toBeInTheDocument();
    expect(within(card).getByText("Seen in surgery")).toBeInTheDocument();
    expect(within(card).getByText("Q1")).toBeInTheDocument();
    expect(within(card).getByText("Q2")).toBeInTheDocument();
    const first = screen.getByRole("region", { name: "Lane one words" });
    expect(within(first).getByRole("button", { name: /Consultation · 15 May 2024/ })).toHaveAttribute("data-state", "checked");
  });

  test("entries in one lane on the same day share one card that says how many there are", async () => {
    inCase("launch");
    const sameDay = Array.from({ length: 5 }, (_, i) => event({ fact_id: `a1111111-1111-4111-8111-11111111110${i}`, kind: "result", event_date: "2024-05-10", summary: `Result ${i}` }));
    serve(timeline({ lanes: [{ key: "lane_one", label: "Lane one words", grouped_by_day: false, events: sameDay, colour: "#2a6f97" }] }));
    renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    const lane = await screen.findByRole("region", { name: "Lane one words" });
    const cards = within(lane).getAllByRole("button", { name: /10 May 2024/ });
    expect(cards).toHaveLength(1);
    expect(within(cards[0]!).getByText("5 entries")).toBeInTheDocument();
    expect(within(lane).getByText("5 entries in this period")).toBeInTheDocument();
  });

  test("a crowded lane folds what does not fit into a counted mark that opens them in the side panel", async () => {
    inCase("launch");
    const busy = Array.from({ length: 40 }, (_, i) => event({ fact_id: `a1111111-1111-4111-8111-1111111111${String(i).padStart(2, "0")}`, event_date: `2024-05-${String((i % 28) + 1).padStart(2, "0")}`, available_at: null, summary: `Entry ${i}` }));
    serve(timeline({ lanes: [{ key: "lane_one", label: "Lane one words", grouped_by_day: false, events: busy, colour: "#2a6f97" }] }));
    const { user } = renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    const lane = await screen.findByRole("region", { name: "Lane one words" });
    const more = within(lane).getAllByRole("button", { name: /^\d+ more entries/ });
    expect(more.length).toBeGreaterThan(0);
    await user.click(more[0]!);
    const panel = await screen.findByRole("complementary", { name: "The entry you opened" });
    expect(within(panel).getAllByRole("button", { name: /^Open .* · / }).length).toBeGreaterThan(1);
    expect(screen.getByText(/^Showing [\d,]+ of 40 entries/)).toBeInTheDocument();
  });

  test("lanes with nothing in the dates collapse into one line that names them", async () => {
    inCase("launch");
    serve(timeline({ lanes: [{ key: "lane_one", label: "Lane one words", grouped_by_day: false, events: [event()], colour: "#2a6f97" }, { key: "lane_two", label: "Lane two words", grouped_by_day: false, events: [] }, { key: "lane_three", label: "Lane three words", grouped_by_day: false, events: [] }] }));
    renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    await screen.findByRole("region", { name: "Lane one words" });
    expect(screen.queryByRole("region", { name: "Lane two words" })).not.toBeInTheDocument();
    expect(screen.getByText("Nothing in these dates: Lane two words · Lane three words")).toBeInTheDocument();
  });

  test("a thing to look at shows how long until the next entry", async () => {
    inCase("launch");
    serve();
    renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    expect(await screen.findByText("86 days. Nothing in the record shows what followed.")).toBeInTheDocument();
  });

  test("names the stretch shown and how detailed the view is", async () => {
    inCase("launch");
    serve();
    renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    await choosePeriod();
    const board = await screen.findByTestId("timeline-board");
    await waitFor(() => expect(board).toHaveAttribute("data-level", "months"));
    const axis = within(board).getByRole("list", { name: "Months" });
    expect(within(axis).getByText("Feb 2024")).toBeInTheDocument();
    expect(within(axis).getByText("May")).toBeInTheDocument();
  });

  test("each line has an icon in its colour, and the legends use the pack's names", async () => {
    inCase("launch");
    serve();
    renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    const first = await screen.findByRole("region", { name: "Lane one words" });
    expect(within(first).getByTestId("lane-icon")).toHaveStyle({ background: "#2a6f97" });
    expect(within(first).getByTestId("lane-icon")).toHaveTextContent("L");
    const kinds = screen.getByRole("list", { name: "Kinds of record" });
    expect(within(kinds).getByText("Source one words")).toBeInTheDocument();
    const dots = screen.getByRole("list", { name: "What the dots mean" });
    expect(within(dots).getByText("Checked by you")).toBeInTheDocument();
    expect(within(dots).getByText("Please check")).toBeInTheDocument();
    expect(within(dots).getByText("Thing to look at")).toBeInTheDocument();
  });

  test("a lane whose pack icon this screen has draws it; any other lane draws its first letter", async () => {
    inCase("launch");
    serve(timeline({ lanes: [
      { key: "lane_one", label: "Zed words", grouped_by_day: false, events: [event({ fact_id: "r1", event_date: "2024-02-01" })], colour: "#2a6f97", icon: "flask" },
      { key: "lane_two", label: "Yak words", grouped_by_day: false, events: [event({ fact_id: "y1", event_date: "2024-03-01" })], colour: "#2a6f97", icon: null },
    ] }));
    renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    const icons = await screen.findAllByTestId("lane-icon");
    expect(icons[0]!.querySelector("svg")).not.toBeNull();
    expect(icons[1]!.querySelector("svg")).toBeNull();
    expect(icons[1]!.textContent).toBe("Y");
  });

  test("entries with no place on any line are listed apart", async () => {
    inCase("launch");
    serve(timeline({ unplaced: [event({ kind: "letter", event_date: null, available_at: null, page_no: 301 })] }));
    renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    const apart = await screen.findByRole("region", { name: "Not on a line yet" });
    expect(within(apart).getByText("p.301")).toBeInTheDocument();
  });

  test("a date worked out or taken from the line above carries a check-the-date mark", async () => {
    inCase("launch");
    serve(timeline({ lanes: [{ key: "lane_0", label: "Lane one words", grouped_by_day: false, events: [
      event({ fact_id: FACT_1, status: "suggested", date_basis: "printed_century" }),
      event({ fact_id: FACT_2, status: "suggested", date_basis: "line_above", event_date: "2024-06-15", available_at: "2024-06-15" }),
    ] }] }));
    renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    await screen.findByRole("region", { name: "Lane one words" });
    expect(screen.getAllByText("Year worked out from the two-digit year on the page, please check").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Date taken from the line above, please check").length).toBeGreaterThan(0);
  });

  test("the date mark is an icon with the full sentence as its name, not words on the card", async () => {
    inCase("launch");
    serve(timeline({ lanes: [{ key: "lane_0", label: "Lane one words", grouped_by_day: false, events: [event({ fact_id: FACT_1, status: "suggested", date_basis: "printed_century" })] }] }));
    renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    const lane = await screen.findByRole("region", { name: "Lane one words" });
    const card = lane.querySelector<HTMLElement>(".av-story-card")!;
    const mark = card.querySelector(".av-story-card__check")!;
    expect(mark.querySelector("svg")).not.toBeNull();
    expect(mark).toHaveAttribute("title", "Year worked out from the two-digit year on the page, please check");
    expect(within(card as HTMLElement).getByText("Year worked out from the two-digit year on the page, please check")).toHaveClass("av-visually-hidden");
    expect(card.textContent).not.toContain("Check the date");
  });

  test("every card has a fixed height inside its row, and the legend explains the date mark", async () => {
    inCase("launch");
    serve(timeline({ lanes: [{ key: "lane_0", label: "Lane one words", grouped_by_day: false, events: [event({ fact_id: FACT_1, status: "suggested", date_basis: "line_above" })] }] }));
    renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    const lane = await screen.findByRole("region", { name: "Lane one words" });
    expect(lane.querySelector<HTMLElement>(".av-story-card")!.style.height).toBe(`${ROW - 6}px`);
    const dots = screen.getByRole("list", { name: "What the dots mean" });
    expect(within(dots).getByText("Check the date")).toBeInTheDocument();
  });

  test("entries with a printed date show no mark", async () => {
    inCase("launch");
    serve(timeline({ lanes: [{ key: "lane_0", label: "Lane one words", grouped_by_day: false, events: [event({ date_basis: "printed" })] }] }));
    renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    await screen.findByRole("region", { name: "Lane one words" });
    expect(screen.queryByText(/please check$/)).toBeNull();
  });

  test("the unplaced list runs by page and then by word order, nulls last", async () => {
    inCase("launch");
    const ids = ["a", "b", "c", "d"].map((c) => c.repeat(8) + "-0000-4000-8000-000000000000");
    serve(timeline({ unplaced: [
      event({ fact_id: ids[0]!, event_date: null, available_at: null, page_no: 5, first_word_n: null, summary: "S-null" }),
      event({ fact_id: ids[1]!, event_date: null, available_at: null, page_no: 5, first_word_n: 9, summary: "S-nine" }),
      event({ fact_id: ids[2]!, event_date: null, available_at: null, page_no: 5, first_word_n: 2, summary: "S-two" }),
      event({ fact_id: ids[3]!, event_date: null, available_at: null, page_no: 3, first_word_n: 50, summary: "S-early" }),
    ] }));
    renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    const apart = await screen.findByRole("region", { name: "Not on a line yet" });
    const order = within(apart).getAllByRole("button").map((b) => b.textContent);
    expect(order).toEqual(["S-early", "S-two", "S-nine", "S-null"]);
  });

  test("ends with the way on to the things we found, and not when there are none", async () => {
    inCase("launch");
    serve();
    const first = renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    expect(await screen.findByRole("link", { name: "Look at the 1 thing we found" })).toHaveAttribute("href", `/cases/${CASE_A}/things-to-look-at`);
    first.unmount();
    serve(timeline({ counts: { checked: 2, please_check: 1, things_to_look: 0, not_linked: 1, undated: 0, total: 3 } }));
    renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    await screen.findByRole("region", { name: "Lane one words" });
    expect(screen.queryByRole("link", { name: /we found/ })).not.toBeInTheDocument();
  });

  test("shows a banner and link to Read when the calendar is empty but entries lack dates", async () => {
    inCase("launch");
    serve(timeline({
      lanes: [{ key: "lane_0", label: "Lane one words", grouped_by_day: false, events: [event({ event_date: null, available_at: null })] }],
      unplaced: [],
      counts: { checked: 1, please_check: 0, things_to_look: 0, not_linked: 1, undated: 1, total: 1 },
    }));
    renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    const banner = await screen.findByTestId("timeline-undated-banner");
    expect(banner).toHaveTextContent(/no confirmed date yet/);
    expect(within(banner).getByRole("link", { name: "Go to Read" }).getAttribute("href")).toContain(`/cases/${CASE_A}`);
  });
});

describe("the side panel", () => {
  test("opening a card shows the entry, its page and the ways on, and puts it in the address", async () => {
    inCase("launch");
    serve();
    const { user, router } = renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    await user.click(await screen.findByRole("button", { name: /Result · 19 February 2024/ }));
    const panel = await screen.findByRole("complementary", { name: "The entry you opened" });
    expect(within(panel).getByRole("heading", { name: "Result · 19 February 2024" })).toBeInTheDocument();
    expect(within(panel).getByText("Please check")).toBeInTheDocument();
    expect(within(panel).getByText("Thing to look at")).toBeInTheDocument();
    expect(within(panel).getByText("Linked to 2 questions")).toBeInTheDocument();
    expect(within(panel).getByRole("link", { name: "Open page 214 in Read" })).toHaveAttribute("href", `/cases/${CASE_A}/read/214?fact=${FACT_2}`);
    expect(within(panel).getByRole("link", { name: "Open this day as it was seen" })).toHaveAttribute("href", entryHref(CASE_A, event({ fact_id: FACT_2, event_date: "2024-02-19" })));
    expect(router.state.location.search).toContain(`entry=${FACT_2}`);
  });

  test("steps to the later and earlier entry across lanes", async () => {
    inCase("launch");
    serve();
    const { user } = renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    await user.click(await screen.findByRole("button", { name: /Result · 19 February 2024/ }));
    const panel = await screen.findByRole("complementary", { name: "The entry you opened" });
    await user.click(within(panel).getByRole("button", { name: "Later entry" }));
    expect(await within(panel).findByRole("heading", { name: "Consultation · 15 May 2024" })).toBeInTheDocument();
    expect(within(panel).getByRole("button", { name: "Later entry" })).toBeDisabled();
    await user.click(within(panel).getByRole("button", { name: "Earlier entry" }));
    expect(await within(panel).findByRole("heading", { name: "Result · 19 February 2024" })).toBeInTheDocument();
  });

  test("Escape closes it and puts focus back on the card", async () => {
    inCase("launch");
    serve();
    const { user, router } = renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    const card = await screen.findByRole("button", { name: /Consultation · 15 May 2024/ });
    await user.click(card);
    await screen.findByRole("complementary", { name: "The entry you opened" });
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("complementary", { name: "The entry you opened" })).not.toBeInTheDocument());
    expect(screen.getByRole("button", { name: /Consultation · 15 May 2024/ })).toHaveFocus();
    expect(router.state.location.search).not.toContain("entry=");
  });

  test("Escape that a dialog or menu already handled does not close the panel", async () => {
    inCase("launch");
    serve();
    const { user } = renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    await user.click(await screen.findByRole("button", { name: /Consultation · 15 May 2024/ }));
    await screen.findByRole("complementary", { name: "The entry you opened" });
    const handled = (e: KeyboardEvent) => e.preventDefault();
    document.addEventListener("keydown", handled, true);
    await user.keyboard("{Escape}");
    document.removeEventListener("keydown", handled, true);
    expect(screen.getByRole("complementary", { name: "The entry you opened" })).toBeInTheDocument();
  });

  test("an address with an entry opens it straight away", async () => {
    inCase("launch");
    serve();
    renderAt(`/cases/${CASE_A}/timeline?view=chart&entry=${FACT_1}`);
    const panel = await screen.findByRole("complementary", { name: "The entry you opened" });
    expect(within(panel).getByRole("heading", { name: "Consultation · 15 May 2024" })).toBeInTheDocument();
  });

  test("an undated entry opens Read, with no day to open", async () => {
    inCase("launch");
    const undatedId = "00000000-0000-4000-8000-000000000099";
    serve(timeline({ lanes: [{ key: "lane_0", label: "Lane one words", grouped_by_day: false, events: [] }], unplaced: [event({ fact_id: undatedId, event_date: null, available_at: null, page_no: 301 })] }));
    const { user } = renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    const apart = await screen.findByRole("region", { name: "Not on a line yet" });
    await user.click(within(apart).getByRole("button", { name: /Consultation · No date/ }));
    const panel = await screen.findByRole("complementary", { name: "The entry you opened" });
    expect(within(panel).getByRole("link", { name: "Open page 301 in Read" })).toHaveAttribute("href", `/cases/${CASE_A}/read/301?fact=${undatedId}`);
    expect(within(panel).queryByRole("link", { name: "Open this day as it was seen" })).not.toBeInTheDocument();
  });
});

describe("the ribbon and the window", () => {
  // Decided 23 Dec (A-11): the timeline opens on the whole record; the instruction period is one press away.
  test("choosing the instruction period sends it as from and to", async () => {
    inCase("launch");
    const seen = serve();
    renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    await openMore();
    await screen.findByTestId("timeline-ribbon");
    fireEvent.click(screen.getByRole("button", { name: "Instruction period" }));
    await waitFor(() => {
      const last = boardCalls(seen).at(-1)!;
      expect(last.searchParams.get("from")).toBe("2024-02-01");
      expect(last.searchParams.get("to")).toBe("2024-08-31");
    });
    expect(screen.getByRole("button", { name: "Instruction period" })).toHaveAttribute("aria-pressed", "true");
  });

  test("the ribbon asks for the whole record, whatever the window", async () => {
    inCase("launch");
    const seen = serve();
    renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    await openMore();
    await screen.findByTestId("timeline-ribbon");
    const before = seen.length;
    fireEvent.click(screen.getByRole("button", { name: "Instruction period" }));
    await waitFor(() => expect(seenOverviews.some((u) => u.searchParams.has("from"))).toBe(true));
    expect(seenOverviews.some((u) => !u.searchParams.has("from") && !u.searchParams.has("to"))).toBe(true);
    // the board's own counts ask for the window, the ribbon for everything
    expect(seenOverviews.filter((u) => u.searchParams.has("from")).every((u) => u.searchParams.get("from") === "2024-02-01" && u.searchParams.get("to") === "2024-08-31")).toBe(true);
    // Once the period is chosen, every ask the board makes is for that window.
    await waitFor(() => expect(seen.length).toBeGreaterThan(before));
    expect(seen.slice(before).map((u) => `${u.searchParams.get("from")} ${u.searchParams.get("to")}`)).toEqual(seen.slice(before).map(() => "2024-02-01 2024-08-31"));
  });

  test("the window's two ends are sliders that read their dates and move a month with the arrow keys", async () => {
    inCase("launch");
    const seen = serve();
    renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    await choosePeriod();
    const start = await screen.findByRole("slider", { name: "Start of the window" });
    const end = screen.getByRole("slider", { name: "End of the window" });
    await waitFor(() => expect(start).toHaveAttribute("aria-valuetext", "1 February 2024"));
    expect(end).toHaveAttribute("aria-valuetext", "31 August 2024");
    act(() => start.focus());
    fireEvent.keyDown(start, { key: "ArrowRight" });
    await waitFor(() => expect(boardCalls(seen).at(-1)!.searchParams.get("from")).toBe("2024-03-01"));
    expect(start).toHaveAttribute("aria-valuetext", "1 March 2024");
    expect(screen.getByRole("button", { name: "Choose dates" })).toHaveAttribute("aria-pressed", "true");
  });

  test("Whole record clears the window, and Choose dates offers the two date fields", async () => {
    inCase("launch");
    const seen = serve();
    const { user } = renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    await openMore();
    await screen.findByTestId("timeline-ribbon");
    await user.click(screen.getByRole("button", { name: "Whole record" }));
    await waitFor(() => {
      const last = seen.at(-1)!;
      expect(last.searchParams.get("from")).toBeNull();
      expect(last.searchParams.get("to")).toBeNull();
    });
    await user.click(screen.getByRole("button", { name: "Choose dates" }));
    const from = screen.getByLabelText("From");
    await user.clear(from);
    await user.type(from, "2024-03-01");
    await waitFor(() => expect(boardCalls(seen).at(-1)!.searchParams.get("from")).toBe("2024-03-01"));
  });
});

describe("filters", () => {
  test("the Show menu carries the counts for the dates in view and sends the choice", async () => {
    inCase("launch");
    const seen = serve();
    const { user } = renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    await user.click(await screen.findByRole("button", { name: /^Show:/ }));
    const menu = screen.getByRole("menu", { name: "Show" });
    expect(within(menu).getByRole("menuitemcheckbox", { name: "Everything" })).toHaveAttribute("aria-checked", "true");
    expect(within(menu).getByRole("menuitemcheckbox", { name: "Checked by you 2" })).toBeInTheDocument();
    await user.click(within(menu).getByRole("menuitemcheckbox", { name: "Please check 1" }));
    await waitFor(() => expect(seen.at(-1)!.searchParams.get("status")).toBe("suggested"));
    await user.click(screen.getByRole("button", { name: /^Show:/ }));
    await user.click(screen.getByRole("menuitemcheckbox", { name: "Thing to look at 1" }));
    await waitFor(() => expect(seen.at(-1)!.searchParams.get("only")).toBe("things_to_look"));
    await user.click(screen.getByRole("button", { name: /^Show:/ }));
    await user.click(screen.getByRole("menuitemcheckbox", { name: "Not linked to a question 1" }));
    await waitFor(() => expect(seen.at(-1)!.searchParams.get("only")).toBe("not_linked"));
    expect(seen.at(-1)!.searchParams.get("status")).toBeNull();
  });

  test("a status with nothing in the dates is left out of the Show menu", async () => {
    inCase("launch");
    serve(timeline({ status_options: ["verified", "not_linked"], counts: { checked: 2, please_check: 0, things_to_look: 0, not_linked: 1, undated: 0, total: 2 } }));
    const { user } = renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    await user.click(await screen.findByRole("button", { name: /^Show:/ }));
    const menu = screen.getByRole("menu", { name: "Show" });
    expect(within(menu).getByRole("menuitemcheckbox", { name: "Checked by you 2" })).toBeInTheDocument();
    expect(within(menu).queryByRole("menuitemcheckbox", { name: /^Please check/ })).not.toBeInTheDocument();
    expect(within(menu).queryByRole("menuitemcheckbox", { name: /^Thing to look at/ })).not.toBeInTheDocument();
  });

  test("the Question menu sends the question", async () => {
    inCase("launch");
    const seen = serve();
    const { user } = renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    await user.click(await screen.findByRole("button", { name: /^Question:/ }));
    const menu = screen.getByRole("menu", { name: "Linked to" });
    expect(within(menu).getByRole("menuitemcheckbox", { name: "Any question" })).toHaveAttribute("aria-checked", "true");
    await user.click(await within(menu).findByRole("menuitemcheckbox", { name: "Q2" }));
    await waitFor(() => expect(seen.at(-1)!.searchParams.get("question_id")).toBe(Q_2));
  });

  test.each<PackRun>(["launch", "fixture"])("the day switch is named in the %s pack's words and opens the day field", async (run) => {
    inCase(run);
    const seen = serve();
    const { user } = renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    await openMore();
    const toggle = await screen.findByRole("button", { name: "Seen on the day on…" });
    expect(screen.queryByLabelText("Seen on the day on")).not.toBeInTheDocument();
    await user.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    await user.type(screen.getByLabelText("Seen on the day on"), "2024-03-01");
    await waitFor(() => expect(seen.at(-1)!.searchParams.get("as_seen_on")).toBe("2024-03-01"));
    await user.click(toggle);
    await waitFor(() => expect(seen.at(-1)!.searchParams.get("as_seen_on")).toBeNull());
  });
});

describe("the list", () => {
  test("lists entries in date order under month headings, and each opens the side panel", async () => {
    inCase("launch");
    serve();
    const { user } = renderAt(`/cases/${CASE_A}/timeline`);
    const list = await screen.findByTestId("timeline-chronology");
    expect(within(list).getAllByRole("heading").map((h) => h.textContent)).toEqual(["February 2024", "May 2024"]);
    const rows = within(list).getAllByRole("button");
    expect(rows[0]).toHaveAccessibleName(/Result · 19 February 2024/);
    await user.click(rows[0]!);
    const panel = await screen.findByRole("complementary", { name: "The entry you opened" });
    expect(within(panel).getByRole("heading", { name: "Result · 19 February 2024" })).toBeInTheDocument();
  });

  test("the list passes axe", async () => {
    inCase("fixture");
    serve();
    const { container } = renderAt(`/cases/${CASE_A}/timeline`);
    await screen.findByTestId("timeline-chronology");
    expect(await axeViolations(container)).toEqual([]);
  });
});

test("lane entries without a date are listed apart, not stacked on the left of the track", () => {
  const undatedId = "00000000-0000-4000-8000-000000000099";
  const split = splitForTrack(timeline({
    lanes: [{ key: "lane_0", label: "Lane one words", grouped_by_day: false, events: [event(), event({ fact_id: undatedId, event_date: null, available_at: null, page_no: 301 })] }],
    unplaced: [],
  }));
  expect(split.lanes[0]!.events).toHaveLength(1);
  expect(split.unplaced[0]!.page_no).toBe(301);
});

test("entryHref sends dated entries to consultation and undated to Read", () => {
  expect(entryHref(CASE_A, event())).toBe(`/cases/${CASE_A}/consultation/${FACT_1}`);
  expect(entryHref(CASE_A, event({ event_date: null, available_at: null, page_no: 8 }))).toBe(`/cases/${CASE_A}/read/8?fact=${FACT_1}`);
});

test("1,500 events draw in under one second, with a bounded number of cards and an honest count", () => {
  const many = Array.from({ length: 1500 }, (_, i) =>
    event({ fact_id: `00000000-0000-4000-8000-${String(i).padStart(12, "0")}`, page_no: i + 1, event_date: `2024-${String((i % 7) + 2).padStart(2, "0")}-${String((i % 27) + 1).padStart(2, "0")}`, question_ids: i % 3 ? [] : [Q_2] }),
  );
  const lanes = [0, 1, 2, 3, 4].map((n) => ({ key: `lane_${n}`, label: `Lane ${n}`, grouped_by_day: false, events: many.slice(n * 300, n * 300 + 300) }));
  const started = performance.now();
  render(
    <MemoryRouter>
      <TimelineBoard caseId={CASE_A} data={{ lanes, unplaced: [] }} from="2024-02-01" to="2024-08-31" onOpen={() => undefined} />
    </MemoryRouter>,
  );
  const took = performance.now() - started;
  expect(took).toBeLessThan(1000);
  expect(screen.getAllByRole("button").length).toBeLessThan(400);
  expect(screen.getByText(/^Showing [\d,]+ of 1,500 entries/)).toBeInTheDocument();
});

describe("the calm layout", () => {
  test("the More button and the empty panel are on the screen from the start", async () => {
    inCase("launch");
    serve();
    renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    await screen.findByTestId("timeline-board");
    expect(screen.getByRole("button", { name: "More" })).toBeInTheDocument();
    const empty = screen.getByRole("complementary", { name: "Selected entry" });
    expect(within(empty).getByRole("heading", { name: "Choose an entry" })).toBeInTheDocument();
  });

  test("the date card names the span and counts the entries in view", async () => {
    inCase("launch");
    serve();
    renderAt(`/cases/${CASE_A}/timeline`);
    expect(await screen.findByText("2 entries in these dates")).toBeInTheDocument();
  });

  test("the key and the count stay under the list view too", async () => {
    inCase("launch");
    serve();
    renderAt(`/cases/${CASE_A}/timeline`);
    await screen.findByTestId("timeline-chronology");
    expect(screen.getByText(/^Showing 2 of 2 entries in these dates/)).toBeInTheDocument();
    expect(screen.getByRole("list", { name: "What the dots mean" })).toBeInTheDocument();
  });

  test("the key to the colours and marks starts folded away", async () => {
    inCase("launch");
    serve();
    renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    const dots = await screen.findByRole("list", { name: "What the dots mean" });
    const fold = dots.closest("details")!;
    expect(fold).not.toHaveAttribute("open");
    expect(within(fold).getByText("What the colours and marks mean")).toBeInTheDocument();
    expect(within(fold).getByRole("list", { name: "Kinds of record" })).toBeInTheDocument();
  });

  test("kinds of record show the pack's words, never a raw key", async () => {
    inCase("launch");
    serve(timeline({ sources: [{ key: "out_of_hours", label: "out_of_hours", colour: "#2a6f97" }, { key: "witness_statement", label: "witness_statement", colour: "#b5651d" }, { key: "hospital", label: "Hospital notes", colour: null }] }));
    renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    const kinds = await screen.findByRole("list", { name: "Kinds of record" });
    expect(within(kinds).getByText("Out of hours")).toBeInTheDocument();
    expect(within(kinds).getByText("Witness statement")).toBeInTheDocument();
    expect(within(kinds).getByText("Hospital notes")).toBeInTheDocument();
    expect(kinds.textContent).not.toMatch(/_/);
  });

  test("the panel shows the words from the page in a quote, a date warning, the page, and one main button", async () => {
    inCase("launch");
    serve(timeline({ lanes: [{ key: "lane_one", label: "Lane one words", grouped_by_day: false, colour: "#2a6f97", events: [event({ status: "suggested", date_basis: "printed_century", summary: "tired, TFT requested" })] }] }));
    const { user } = renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    await user.click(await screen.findByRole("button", { name: /Consultation · 15 May 2024/ }));
    const panel = await screen.findByRole("complementary", { name: "The entry you opened" });
    expect(panel.querySelector("blockquote")).toHaveTextContent("tired, TFT requested");
    expect(within(panel).getByText("Year worked out from the two-digit year on the page, please check")).toBeInTheDocument();
    const main = within(panel).getByRole("link", { name: "Open page 118 in Read" });
    expect(main).not.toHaveClass("av-button--secondary");
    expect(main).not.toHaveClass("av-button--quiet");
    expect(within(panel).getByRole("link", { name: "Open this day as it was seen" })).toHaveClass("av-button--quiet");
  });

  test("the panel says when the day it arrived rests only on the software's page label", async () => {
    inCase("launch");
    serve(timeline({ lanes: [{ key: "lane_one", label: "Lane one words", grouped_by_day: false, colour: "#2a6f97", events: [event({ availability_basis: "software_label" })] }] }));
    const { user } = renderAt(`/cases/${CASE_A}/timeline?view=chart`);
    await user.click(await screen.findByRole("button", { name: /Consultation · 15 May 2024/ }));
    const panel = await screen.findByRole("complementary", { name: "The entry you opened" });
    expect(await within(panel).findByText("We think this is a consultation. Please check the page.")).toBeInTheDocument();
  });
});

test("a date before birth or after today is listed under Dates we weren't sure of, and opens (U-052)", async () => {
  inCase("launch");
  const misread = event({ fact_id: "f5555555-5555-4555-8555-555555555555", kind: "letter", page_no: 7, event_date: "1186-03-04", available_at: null, summary: "misread entry" });
  serve({ ...timeline(), doubtful: [misread] } as ReturnType<typeof timeline>);
  const { user } = renderAt(`/cases/${CASE_A}/timeline?view=chart`);
  const section = await screen.findByRole("region", { name: "Dates we weren't sure of" });
  expect(within(section).getByText("p.7")).toBeInTheDocument();
  await user.click(within(section).getByRole("button", { name: /Letter · 4 March 1186/ }));
  expect(await screen.findByRole("complementary", { name: "The entry you opened" })).toBeInTheDocument();
});

describe("the first screen", () => {
  test("the list is shown first, with one control to see it as a chart and back (U-075)", async () => {
    inCase("launch");
    serve();
    const { user } = renderAt(`/cases/${CASE_A}/timeline`);
    await screen.findByTestId("timeline-chronology");
    expect(screen.queryByTestId("timeline-board")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "See it as a chart" }));
    await screen.findByTestId("timeline-board");
    await user.click(screen.getByRole("button", { name: "See it as a list" }));
    await screen.findByTestId("timeline-chronology");
  });

  test("the time window, the ribbon and the day wait behind one More control (U-038)", async () => {
    inCase("launch");
    serve();
    const { user, container } = renderAt(`/cases/${CASE_A}/timeline`);
    await screen.findByTestId("timeline-chronology");
    expect(screen.getByRole("button", { name: /^Show:/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Question:/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Whole record" })).not.toBeInTheDocument();
    expect(screen.queryByTestId("timeline-ribbon")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Seen on the day/ })).not.toBeInTheDocument();
    const more = screen.getByRole("button", { name: "More" });
    expect(more).toHaveAttribute("aria-expanded", "false");
    await user.click(more);
    expect(more).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("button", { name: "Whole record" })).toBeInTheDocument();
    expect(await screen.findByTestId("timeline-ribbon")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Seen on the day on…" })).toBeInTheDocument();
    expect(await axeViolations(container)).toEqual([]);
  });

  test("the day control never reads 'on on' while the words are still loading (U-075)", async () => {
    inCase("launch");
    serve();
    server.use(http.get("/v1/cases/:caseId/timeline", () => new Promise<never>(() => undefined)));
    const { user } = renderAt(`/cases/${CASE_A}/timeline`);
    await user.click(await screen.findByRole("button", { name: "More" }));
    expect(screen.getByRole("button", { name: "The record on a chosen day…" })).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/\bon on\b/);
  });

  test("the same test repeated on one day is one row in the list, and opens every one (U-075)", async () => {
    inCase("launch");
    const twice = [1, 2].map((n) =>
      event({ fact_id: `e${n}111111-1111-4111-8111-111111111111`, kind: "result", page_no: 40 + n, event_date: "2024-03-02", series_key: "results:1", summary: `Hb ${n}` }),
    );
    const bar = { key: "results:1", label: "Haemoglobin", first: "2024-03-02", last: "2024-03-02", count: 2, fact_ids: twice.map((e) => e.fact_id) };
    serve(
      timeline({
        lanes: [{ key: "lane_0", label: "Lane one words", grouped_by_day: false, events: twice, series: [bar] }],
        unplaced: [],
        chronology: twice.map((e) => ({ fact_id: e.fact_id, lane_key: "lane_0", lane_label: "Lane one words" })),
      }),
    );
    const { user } = renderAt(`/cases/${CASE_A}/timeline`);
    const list = await screen.findByTestId("timeline-chronology");
    const rows = within(list).getAllByRole("button");
    expect(rows).toHaveLength(1);
    expect(rows[0]).toHaveAccessibleName(/Haemoglobin · 2 entries · 2 March 2024/);
    await user.click(rows[0]!);
    const panel = await screen.findByRole("complementary", { name: "The entry you opened" });
    expect(within(panel).getByRole("button", { name: /^Open .*Hb 2/ })).toBeInTheDocument();
  });
});

test("an entry a question names says so, never 'Not linked' (U-075)", async () => {
  inCase("launch");
  const named = event({ question_ids: [], named_by_question_ids: [Q_2] } as Partial<ReturnType<typeof event>>);
  serve(timeline({ lanes: [{ key: "lane_0", label: "Lane one words", grouped_by_day: false, events: [named] }], unplaced: [], chronology: [{ fact_id: named.fact_id, lane_key: "lane_0", lane_label: "Lane one words" }] }));
  renderAt(`/cases/${CASE_A}/timeline?entry=${named.fact_id}`);
  const panel = await screen.findByRole("complementary", { name: "The entry you opened" });
  expect(await within(panel).findByText("Q2 mentions this date")).toBeInTheDocument();
  expect(within(panel).queryByText("Not linked to a question")).not.toBeInTheDocument();
});

test("two different prescriptions on one day are one row in the list (U-075)", async () => {
  inCase("launch");
  const two = [1, 2].map((n) =>
    event({ fact_id: `d${n}111111-1111-4111-8111-111111111111`, kind: "prescription", page_no: 50 + n, event_date: "2024-03-02", series_key: null, summary: `Medicine ${n}` }),
  );
  const lane = { key: "lane_0", label: "Lane one words", events: two, series: [], grouped_by_day: true };
  serve(
    timeline({
      lanes: [lane],
      unplaced: [],
      chronology: two.map((e) => ({ fact_id: e.fact_id, lane_key: "lane_0", lane_label: "Lane one words" })),
    }),
  );
  renderAt(`/cases/${CASE_A}/timeline`);
  const list = await screen.findByTestId("timeline-chronology");
  const rows = within(list).getAllByRole("button");
  expect(rows).toHaveLength(1);
  expect(rows[0]).toHaveAccessibleName(/Lane one words · 2 entries · 2 March 2024/);
  expect(rows[0]).toHaveTextContent("Medicine 1 · Medicine 2");
});
