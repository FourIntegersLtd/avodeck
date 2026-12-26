// S15, the left column: the long lists (findings not checked yet, checked facts not on the question) draw the first
// five, the rest on asking, and "Not checked yet" opens and closes. Nothing is dropped or re-ordered.
import { readFileSync } from "node:fs";
import { act, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";
import { queryClient } from "../../foundation/lib/resourceCache";
import { http, json, server } from "../../test/api";
import { CASE_A } from "../../test/fixtures";
import { axeViolations, renderAt } from "../../test/render";
import { chip, lintIssue, opinionOut, Q1, Q2, serve, suggestedFact, workspace } from "./testing";
import { WRITE_MESSAGES as M } from "./words";

const url = `/cases/${CASE_A}/opinion?q=${Q1}`;
const id = (n: number) => `f0000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const findings = (count: number) => Array.from({ length: count }, (_, i) => suggestedFact({ fact_id: id(i + 1), value: `Finding ${i + 1}` }));
const unlinked = (count: number) => Array.from({ length: count }, (_, i) => chip({ fact_id: id(i + 101), value: `Loose fact ${i + 1}` }));

function start(over: Parameters<typeof workspace>[1]) {
  server.use(http.get("/v1/feature-flags", () => json({ flags: { verify_at_cite: true } })));
  serve("launch", { workspace: workspace("launch", over) });
  return renderAt(url);
}

const section = async (name: RegExp) => (await screen.findByRole("heading", { name })).closest("section")!;
const drawn = (el: HTMLElement, words: RegExp) => within(el).queryAllByText(words).map((n) => n.textContent);
const names = (word: string, count: number) => Array.from({ length: count }, (_, i) => `${word} ${i + 1}`);

describe("Not checked yet", () => {
  test("draws the first five in the server's order, then all of them on asking", async () => {
    const { user } = start({ suggested: findings(12) });
    const list = await section(/Not checked yet/);
    expect(drawn(list, /^Finding \d+$/)).toEqual(names("Finding", 5));
    await user.click(within(list).getByRole("button", { name: "Show all 12" }));
    expect(drawn(list, /^Finding \d+$/)).toEqual(names("Finding", 12));
    expect(await axeViolations(list)).toEqual([]);
    await user.click(within(list).getByRole("button", { name: "Show fewer" }));
    expect(drawn(list, /^Finding \d+$/)).toEqual(names("Finding", 5));
  });

  test("the heading carries the count and closes and opens the section", async () => {
    const { user } = start({ suggested: findings(12) });
    const list = await section(/Not checked yet/);
    const heading = within(list).getByRole("button", { name: "Not checked yet 12" });
    expect(heading).toHaveAttribute("aria-expanded", "true");
    const body = document.getElementById(heading.getAttribute("aria-controls")!)!;
    expect(body).toBeVisible();
    await user.click(heading);
    expect(heading).toHaveAttribute("aria-expanded", "false");
    expect(body).not.toBeVisible();
    expect(within(list).queryByRole("button", { name: "Show all 12" })).not.toBeInTheDocument();
    await user.click(heading);
    expect(body).toBeVisible();
  });

  test("with three findings there is no Show all", async () => {
    start({ suggested: findings(3) });
    const list = await section(/Not checked yet/);
    expect(drawn(list, /^Finding \d+$/)).toEqual(names("Finding", 3));
    expect(within(list).queryByRole("button", { name: /Show all/ })).not.toBeInTheDocument();
  });

  test("another question starts open with the first five", async () => {
    const { user, router } = start({ suggested: findings(12) });
    let list = await section(/Not checked yet/);
    await user.click(within(list).getByRole("button", { name: "Show all 12" }));
    await user.click(within(list).getByRole("button", { name: "Not checked yet 12" }));
    await act(() => router.navigate(`/cases/${CASE_A}/opinion?q=${Q2}`));
    await screen.findByRole("heading", { name: "The facts for question 2" });
    list = await section(/Not checked yet/);
    expect(within(list).getByRole("button", { name: "Not checked yet 12" })).toHaveAttribute("aria-expanded", "true");
    expect(drawn(list, /^Finding \d+$/)).toEqual(names("Finding", 5));
  });
});

describe("Checked, not linked to this question yet", () => {
  test("starts closed with its count, then draws five of eight, then all of them on asking", async () => {
    const { user } = start({ unlinked: unlinked(8) });
    const list = await section(/Checked, not linked/);
    const heading = within(list).getByRole("button", { name: "Checked, not linked to this question yet 8" });
    expect(heading).toHaveAttribute("aria-expanded", "false");
    expect(drawn(list, /^Loose fact \d+$/)).toEqual([]);
    await user.click(heading);
    expect(drawn(list, /^Loose fact \d+$/)).toEqual(names("Loose fact", 5));
    await user.click(within(list).getByRole("button", { name: "Show all 8" }));
    expect(drawn(list, /^Loose fact \d+$/)).toEqual(names("Loose fact", 8));
    await user.click(within(list).getByRole("button", { name: "Show fewer" }));
    expect(drawn(list, /^Loose fact \d+$/)).toEqual(names("Loose fact", 5));
  });
});

describe("the left column", () => {
  const facts = (count: number) => Array.from({ length: count }, (_, i) => chip({ fact_id: id(i + 201), value: `Own fact ${i + 1}` }));
  const clips = (count: number) =>
    Array.from({ length: count }, (_, i) => ({
      id: id(i + 301), page_no: 1, region: { x0: 0.1, y0: 0.2, x1: 0.6, y1: 0.4 }, rotation: 0, label: `Clip name ${i + 1}`, width_px: 900,
      height_px: 400, sha256: "a".repeat(64), created_by: "p", created_at: "2026-11-17T10:00:00Z", removed_at: null,
    }));
  const withClips = (over: Parameters<typeof workspace>[1]) => {
    const view = start(over);
    server.use(
      http.get("/v1/cases/:caseId/clips", () => json({ clips: clips(2) })),
      http.get("/v1/cases/:caseId/clips/:id/image", () => json({}, 404)),
    );
    return view;
  };

  test("runs facts, not checked yet, clips, then not linked", async () => {
    const { container } = withClips({ suggested: findings(2), unlinked: unlinked(2) });
    await screen.findByRole("button", { name: "Clips 2" });
    const headings = within(container.querySelector("aside")!).getAllByRole("heading", { level: 3 }).map((h) => h.textContent);
    expect(headings.slice(0, 4)).toEqual([
      "The facts for question 1", "Not checked yet 2", "Clips 2", "Checked, not linked to this question yet 2",
    ]);
  });

  test("the facts are always open: the first eight, then all of them on asking", async () => {
    const { user } = start({ chips: facts(11) });
    const list = await section(/The facts for question/);
    expect(within(list).queryByRole("button", { name: /The facts for question/ })).not.toBeInTheDocument();
    expect(drawn(list, /^Own fact \d+$/)).toEqual(names("Own fact", 8));
    await user.click(within(list).getByRole("button", { name: "Show all 11" }));
    expect(drawn(list, /^Own fact \d+$/)).toEqual(names("Own fact", 11));
    await user.click(within(list).getByRole("button", { name: "Show fewer" }));
    expect(drawn(list, /^Own fact \d+$/)).toEqual(names("Own fact", 8));
  });

  test("the clips start closed, and the panel shows when they are opened", async () => {
    const { user } = withClips({});
    const heading = await screen.findByRole("button", { name: "Clips 2" });
    expect(heading).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("region", { name: "Clips" })).not.toBeInTheDocument();
    await user.click(heading);
    expect(heading).toHaveAttribute("aria-expanded", "true");
    const panel = screen.getByRole("region", { name: "Clips" });
    expect(await within(panel).findByText("Clip name 1")).toBeInTheDocument();
  });
});

describe("Use for this question", () => {
  test("opens the whole facts list, so a fact from a late page is there to see", async () => {
    const own = Array.from({ length: 8 }, (_, i) => chip({ fact_id: id(i + 201), value: `Own fact ${i + 1}`, page_no: i + 1 }));
    const late = chip({ fact_id: id(400), value: "Late fact", page_no: 900 });
    let linked = false;
    const { user } = start({ chips: own, unlinked: [late] });
    server.use(
      http.get("/v1/cases/:caseId/questions/:q/workspace", () => json(workspace("launch", linked ? { chips: [...own, late], unlinked: [] } : { chips: own, unlinked: [late] }))),
      http.post("/v1/cases/:caseId/fact-links", () => {
        linked = true;
        return json({}, 201);
      }),
    );
    const scrolled = vi.fn();
    Element.prototype.scrollIntoView = scrolled;
    const loose = await section(/Checked, not linked/);
    await user.click(within(loose).getByRole("button", { name: /^Checked, not linked/ }));
    await user.click(within(loose).getByRole("button", { name: "Use for this question" }));
    const facts = await section(/The facts for question/);
    const chipButton = await within(facts).findByRole("button", { name: /Late fact/ });
    await waitFor(() => expect(scrolled.mock.contexts).toContain(chipButton));
    expect(drawn(facts, /^Own fact \d+$/)).toEqual(names("Own fact", 8));
  });
});

describe("a linked fact is scrolled to only for the link that asked", () => {
  const own = Array.from({ length: 9 }, (_, i) => chip({ fact_id: id(i + 201), value: `Own fact ${i + 1}`, page_no: 214 }));
  const late = chip({ fact_id: id(400), value: "Late fact", page_no: 900 });
  const after = (chips: typeof own) => json(workspace("launch", { chips, unlinked: [] }));

  /** Links the late fact and holds the reload that follows; `answer` lets it go. */
  async function linkAndHold(over: Parameters<typeof workspace>[1] = {}) {
    const { user } = start({ chips: own, unlinked: [late], ...over });
    await screen.findByRole("heading", { name: /Checked, not linked/ }); // the first read is in
    let release!: (r: Response) => void;
    const held = new Promise<Response>((resolve) => (release = resolve));
    let reads = 0;
    server.use(
      http.get("/v1/cases/:caseId/questions/:q/workspace", () => (++reads, held.then((r) => r.clone()))),
      http.post("/v1/cases/:caseId/fact-links", () => json({}, 201)),
    );
    const scrolled = vi.fn();
    Element.prototype.scrollIntoView = scrolled;
    const loose = await section(/Checked, not linked/);
    await user.click(within(loose).getByRole("button", { name: /^Checked, not linked/ }));
    await user.click(within(loose).getByRole("button", { name: "Use for this question" }));
    await waitFor(() => expect(reads).toBe(1));
    return { user, scrolled, answer: release, reads: () => reads };
  }

  /** Reads the workspace again, now with the linked fact in it, and waits for it to be there. */
  async function laterReload(user: ReturnType<typeof start>["user"], chips: typeof own) {
    server.use(http.get("/v1/cases/:caseId/questions/:q/workspace", () => after(chips)));
    await act(() => queryClient.refetchQueries());
    const facts = await section(/The facts for question/);
    const more = within(facts).queryByRole("button", { name: /^Show all \d+$/ });
    if (more) await user.click(more);
    await within(facts).findByRole("button", { name: /Late fact/ });
    return facts;
  }

  const scrolledToLate = (scrolled: ReturnType<typeof vi.fn>) =>
    scrolled.mock.contexts.filter((el) => (el as HTMLElement).textContent?.includes("Late fact"));

  test("not after Show fewer is pressed before the reload answers", async () => {
    const { user, scrolled, answer } = await linkAndHold();
    const facts = await section(/The facts for question/);
    await user.click(within(facts).getByRole("button", { name: "Show fewer" }));
    await act(async () => answer(after([...own, late])));
    await user.click(await within(facts).findByRole("button", { name: "Show all 10" })); // the expert looks again, later
    await laterReload(user, [...own, late, chip({ fact_id: id(401), value: "Newer fact" })]);
    expect(scrolledToLate(scrolled)).toEqual([]);
  });

  test("not after Add the page narrows the list before the reload answers", async () => {
    const issue = lintIssue({ words: "page 214", sentence_start: 0, sentence_end: 17 });
    const { user, scrolled, answer } = await linkAndHold({ opinion: opinionOut({ body: "Noted (page 214).", lint: [issue] }) });
    await user.click(screen.getByRole("button", { name: M["write.opinion.add_page"]! }));
    await act(async () => answer(after([...own, late])));
    await laterReload(user, [...own, { ...late, page_no: 214 }]);
    expect(scrolledToLate(scrolled)).toEqual([]);
  });

  test("not after the reload failed", async () => {
    const { user, scrolled, answer, reads } = await linkAndHold();
    await act(async () => answer(json({}, 500)));
    await waitFor(() => expect(reads()).toBe(2), { timeout: 4000 }); // the one retry
    await act(() => new Promise((r) => setTimeout(r, 50)));
    await laterReload(user, [...own, late]);
    expect(scrolledToLate(scrolled)).toEqual([]);
  });
});

describe("the page filter and the lists", () => {
  const own = [chip({ fact_id: id(201), value: "Own fact 1", page_no: 118 }), chip({ fact_id: id(202), value: "Own fact 2", page_no: 214 }), chip({ fact_id: id(203), value: "Own fact 3", page_no: 214 })];
  const loose = (page: (n: number) => number) => unlinked(8).map((c, i) => ({ ...c, page_no: page(i + 1) }));
  const filtered = async (page: (n: number) => number) => {
    const issue = lintIssue({ words: "page 214", sentence_start: 0, sentence_end: 17 });
    const view = start({ chips: own, unlinked: loose(page), opinion: opinionOut({ body: "Noted (page 214).", lint: [issue] }) });
    await view.user.click(await screen.findByRole("button", { name: M["write.opinion.add_page"]! }));
    return view;
  };

  test("rows and counts are those of the page, and Show all facts restores them", async () => {
    const { user } = await filtered((n) => (n > 6 ? 214 : 1));
    const facts = await section(/The facts for question/);
    const other = await section(/Checked, not linked/);
    expect(drawn(facts, /^Own fact \d+$/)).toEqual(["Own fact 2", "Own fact 3"]);
    await user.click(within(other).getByRole("button", { name: "Checked, not linked to this question yet 2" }));
    expect(drawn(other, /^Loose fact \d+$/)).toEqual(["Loose fact 7", "Loose fact 8"]);
    await user.click(within(facts).getByRole("button", { name: M["write.opinion.all_facts"]! }));
    expect(drawn(facts, /^Own fact \d+$/)).toEqual(names("Own fact", 3));
    expect(within(other).getByRole("button", { name: "Checked, not linked to this question yet 8" })).toBeInTheDocument();
    expect(drawn(other, /^Loose fact \d+$/)).toEqual(names("Loose fact", 5));
  });

  test("with nothing on the page the heading says 0 and the section says so", async () => {
    const { user } = await filtered(() => 1);
    const other = await section(/Checked, not linked/);
    await user.click(within(other).getByRole("button", { name: "Checked, not linked to this question yet 0" }));
    expect(within(other).getByText("Nothing here for this page.")).toBeInTheDocument();
  });
});

test("a focus ring inside a scrolling list is not cut off", () => {
  const css = readFileSync("src/capabilities/write/write.css", "utf8");
  expect(css).toMatch(/\.av-write-scroll \{[^}]*padding: var\(--space-2\)/);
  // ...and a row that focus scrolls into view stops short of the edge, so its ring is whole there too.
  expect(css).toMatch(/\.av-write-scroll \{[^}]*scroll-padding: var\(--space-2\)/);
});
