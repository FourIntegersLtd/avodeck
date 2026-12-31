// S12 One consultation as the clinician saw it: the title is the pack's, later entries are counted and
// folded away, entries with no known arrival are shown as not known, the guidance in force is named (label and
// link only), the expert keeps a note, and changes when something arrived with a reason.
import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";
import { http, HttpResponse, json, server } from "../../test/api";
import { CASE_A } from "../../test/fixtures";
import { axeViolations, renderAt } from "../../test/render";
import { forgetPages } from "../../foundation/lib/pageImageCache";
import { FACT_1, FACT_2, FACT_3, casePack, comment, consultation, entry, inCase, launchWords, type PackRun } from "./testing";

function serve(body = consultation()) {
  const calls: Array<{ method: string; url: URL; body: unknown }> = [];
  server.use(
    http.get("/v1/cases/:caseId/consultations/:factId", ({ request }) => {
      calls.push({ method: "GET", url: new URL(request.url), body: null });
      return json(body);
    }),
    http.put("/v1/cases/:caseId/consultations/:factId/note", async ({ request }) => {
      const sent = await request.json();
      calls.push({ method: "PUT", url: new URL(request.url), body: sent });
      return json({ fact_id: FACT_1, body: (sent as { body: string }).body });
    }),
    http.patch("/v1/cases/:caseId/facts/:factId/availability", async ({ request, params }) => {
      const sent = (await request.json()) as { available_at: string | null; unknown: boolean };
      calls.push({ method: "PATCH", url: new URL(request.url), body: sent });
      return json({ fact_id: String(params.factId), available_at: sent.available_at, unknown: sent.unknown });
    }),
    http.get("/v1/cases/:caseId/consultations/:factId/later-notes", () =>
      json({ notes: [{ fact_id: FACT_3, kind: "consultation", page_no: 131, event_date: "2024-08-08", available_at: "2024-08-09", has_note: true }] }),
    ),
    http.get("/v1/cases/:caseId/pages/:pageNo/image", () => new HttpResponse(new Uint8Array([137, 80, 78, 71]), { headers: { "content-type": "image/png" } })),
    http.get("/v1/cases/:caseId/comments", () => json({ comments: [comment()] })),
    http.post("/v1/cases/:caseId/comments", async ({ request }) => {
      const sent = (await request.json()) as { body: string };
      calls.push({ method: "POST", url: new URL(request.url), body: sent });
      return json(comment({ body: sent.body }), 201);
    }),
  );
  return calls;
}
const open = () => renderAt(`/cases/${CASE_A}/consultation/${FACT_1}`);

test("an undated entry shows a notice and a link to Read on the page", async () => {
  inCase("launch");
  server.use(
    http.get("/v1/cases/:caseId/consultations/:factId", () =>
      HttpResponse.json({ error: { code: "undated_entry", message: "This entry has no visit date yet.", page_no: 8 } }, { status: 422 }),
    ),
  );
  renderAt(`/cases/${CASE_A}/consultation/${FACT_1}`);
  expect(await screen.findByText(/needs a date on the timeline/)).toBeVisible();
  expect(screen.getByRole("link", { name: "Open in Read" })).toHaveAttribute("href", `/cases/${CASE_A}/read/8?fact=${FACT_1}`);
});

describe.each<PackRun>(["launch", "fixture"])("under the %s packs", (run) => {
  test("is titled with the pack's words for the day, asks for the day as seen, and passes axe", async () => {
    inCase(run);
    const calls = serve(consultation({ title: run === "launch" ? "As the clinician saw it" : "What the assessor had in hand" }));
    const { container } = open();
    const title = run === "launch" ? "As the clinician saw it on 15 May 2024" : "What the assessor had in hand on 15 May 2024";
    expect(await screen.findByRole("heading", { level: 2, name: "Consultation · 15 May 2024" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: new RegExp(`^${title}`) })).toHaveAttribute("aria-pressed", "true");
    expect(calls[0]!.url.searchParams.get("as_seen")).toBe("true");
    if (run === "fixture") expect(document.body.textContent).not.toMatch(launchWords());
    expect(await axeViolations(container)).toEqual([]);
  });
});

test("shows what was in the record, folds what came later with its count, and lists what is not known", async () => {
  inCase("launch");
  serve();
  const { user } = open();
  const seen = await screen.findByRole("region", { name: "What was in the record that day" });
  expect(within(seen).getByText("p.117")).toBeInTheDocument();
  const later = screen.getByText("Show what came later (1)").closest("details")!;
  expect(later).not.toHaveAttribute("open");
  await user.click(screen.getByText("Show what came later (1)"));
  expect(later).toHaveAttribute("open");
  expect(within(later).getByText("p.301")).toBeInTheDocument();
  const unknown = screen.getByRole("region", { name: "Not known when this arrived" });
  expect(within(unknown).getByText("p.150")).toBeInTheDocument();
  expect(within(unknown).getByText("We have not placed it before this visit.")).toBeInTheDocument();
});

test("names the guidance in force with its version and a link, and nothing else of it", async () => {
  inCase("launch");
  serve();
  open();
  const guidance = await screen.findByRole("region", { name: "Guidance in force that day" });
  expect(within(guidance).getByRole("link", { name: "Guidance title (G1)" })).toHaveAttribute("href", "https://example.test/g1");
  expect(within(guidance).getByText("2023 edition")).toBeInTheDocument();
});

test("guidance not matched to the questions is folded away, not shown as if it applied", async () => {
  inCase("launch");
  serve(consultation({ ...({ other_guidance: [{ code: "G2", title: "Another subject", version_label: "2019 edition", url: null }] } as object) }));
  const { user } = open();
  const guidance = await screen.findByRole("region", { name: "Guidance in force that day" });
  const folded = within(guidance).getByText("Other guidance in force that day, not matched to the questions (1)");
  expect(folded.closest("details")).not.toHaveAttribute("open");
  expect(folded.closest("details")).toHaveClass("av-understand-later");
  await user.click(folded);
  expect(within(guidance).getByText("Another subject (G2)")).toBeVisible();
});

test("saves your note", async () => {
  inCase("launch");
  const calls = serve(consultation({ note: "Earlier note" }));
  const { user } = open();
  const box = await screen.findByLabelText("Your note");
  expect(box).toHaveValue("Earlier note");
  await user.clear(box);
  await user.type(box, "Looks late");
  await user.click(screen.getByRole("button", { name: "Save note" }));
  await waitFor(() => expect(calls.find((c) => c.method === "PUT")?.body).toEqual({ body: "Looks late" }));
  expect(await screen.findByText("Your note is saved.")).toBeInTheDocument();
});

test("changing when something arrived needs a reason", async () => {
  inCase("launch");
  const calls = serve();
  const { user } = open();
  const unknown = await screen.findByRole("region", { name: "Not known when this arrived" });
  await user.click(within(unknown).getByRole("button", { name: "Set arrival" }));
  const dialog = await screen.findByRole("dialog", { name: "When did this arrive?" });
  const save = within(dialog).getByRole("button", { name: "Save" });
  await user.type(within(dialog).getByLabelText("Date it arrived"), "2024-05-11");
  expect(save).toBeDisabled();
  await user.type(within(dialog).getByLabelText("Why are you changing it?"), "Stamped by the surgery on the 11th");
  await user.click(save);
  await waitFor(() => expect(calls.find((c) => c.method === "PATCH")?.body).toEqual({ available_at: "2024-05-11", unknown: false, reason: "Stamped by the surgery on the 11th" }));
  expect((calls.find((c) => c.method === "PATCH")!.url.pathname)).toContain("f4444444");
});

test("you can say it is not known when something arrived, with a reason", async () => {
  inCase("launch");
  const calls = serve();
  const { user } = open();
  const unknown = await screen.findByRole("region", { name: "Not known when this arrived" });
  await user.click(within(unknown).getByRole("button", { name: "Set arrival" }));
  const dialog = await screen.findByRole("dialog", { name: "When did this arrive?" });
  await user.click(within(dialog).getByLabelText("It is not known when it arrived"));
  await user.type(within(dialog).getByLabelText("Why are you changing it?"), "No stamp on the page");
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.method === "PATCH")?.body).toEqual({ available_at: null, unknown: true, reason: "No stamp on the page" }));
});

test("comments carry a warning that they may have to be shared, and you can add one", async () => {
  inCase("launch");
  const calls = serve();
  const { user } = open();
  const region = await screen.findByRole("region", { name: "Comments" });
  expect(within(region).getByText("Comments are working notes. They never go into your report, but they may have to be shared if the court asks.")).toBeInTheDocument();
  expect(await within(region).findByText("Ask about the earlier visit")).toBeInTheDocument();
  await user.type(within(region).getByLabelText("Add a comment"), "Check the letter");
  await user.click(within(region).getByRole("button", { name: "Add comment" }));
  await waitFor(() => expect(calls.find((c) => c.method === "POST")?.body).toEqual({ target_kind: "fact", target_id: FACT_1, body: "Check the letter" }));
});

describe("as the design shows it", () => {
  test("links back to the timeline, shows the questions it bears on and what each entry says", async () => {
    inCase("launch");
    serve();
    open();
    const back = await screen.findAllByRole("link", { name: "The timeline" });
    expect(back[0]).toHaveAttribute("href", `/cases/${CASE_A}/timeline`);
    const bears = screen.getByLabelText("Linked to");
    expect(within(bears).getByText("Q2")).toBeInTheDocument();
    expect(within(bears).getByText("Q3")).toBeInTheDocument();
    const seen = screen.getByRole("region", { name: "What was in the record that day" });
    expect(within(seen).getAllByText("Hb 98, ferritin 9").length).toBeGreaterThan(0);
  });

  // The words fold to two lines; where that hides some, a button shows them all.
  test("folded words can be opened and folded again", async () => {
    inCase("launch");
    const tall = Object.getOwnPropertyDescriptor(Element.prototype, "scrollHeight")!;
    Object.defineProperty(Element.prototype, "scrollHeight", { configurable: true, get: () => 80 });
    try {
      serve();
      const { user } = open();
      const seen = await screen.findByRole("region", { name: "What was in the record that day" });
      const show = within(seen).getAllByRole("button", { name: "Show all the words" })[0]!;
      expect(show).toHaveAttribute("aria-expanded", "false");
      await user.click(show);
      expect(show).toHaveAccessibleName("Show fewer words");
      expect(show).toHaveAttribute("aria-expanded", "true");
      expect(document.getElementById(show.getAttribute("aria-controls")!)).toHaveClass("av-understand-entry__summary--open");
      await user.click(show);
      expect(show).toHaveAccessibleName("Show all the words");
    } finally {
      Object.defineProperty(Element.prototype, "scrollHeight", tall);
    }
  });

  test("words that fit in two lines have no button", async () => {
    inCase("launch");
    serve();
    open();
    await screen.findByRole("region", { name: "What was in the record that day" });
    expect(screen.queryByRole("button", { name: "Show all the words" })).not.toBeInTheDocument();
  });

  test("an entry with a thing to look at says so", async () => {
    inCase("launch");
    serve(consultation({ visible: [{ ...consultation().visible[0]!, has_finding: true }] }));
    open();
    const seen = await screen.findByRole("region", { name: "What was in the record that day" });
    expect(within(seen).getByText("Thing to look at")).toBeInTheDocument();
  });

  test("the note can be dictated, and 'Save note and continue' saves then opens the things to look at", async () => {
    inCase("launch");
    const calls = serve(consultation({ note: null }));
    server.use(http.get("/v1/cases/:caseId/findings", () => json({ findings: [] })), http.get("/v1/me/checks", () => json({ checks: [] })));
    const { user } = open();
    expect(await screen.findByRole("button", { name: "Dictate" })).toBeInTheDocument();
    await user.type(screen.getByLabelText("Your note"), "Seen late");
    await user.click(screen.getByRole("button", { name: "Save note and continue" }));
    await waitFor(() => expect(calls.find((c) => c.method === "PUT")?.body).toEqual({ body: "Seen late" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Things to look at" })).toBeInTheDocument();
  });

  test("the switch says what is hidden, and turning it off opens what came later", async () => {
    inCase("launch");
    serve();
    const { user } = open();
    const seenOnly = await screen.findByRole("button", { name: /Seen on the day on 15 May 2024/ });
    const toggle = screen.getByRole("button", { name: "With what came later" });
    expect(screen.getByText("Anything that arrived later is hidden")).toBeInTheDocument();
    const later = screen.getByText("Show what came later (1)").closest("details")!;
    expect(later).not.toHaveAttribute("open");
    await user.click(toggle);
    expect(seenOnly).toHaveAttribute("aria-pressed", "false");
    expect(toggle).toHaveAttribute("aria-pressed", "true");
    expect(later).toHaveAttribute("open");
  });

  test("the page comes before the cards, and the note sits under it with a way back at the foot", async () => {
    inCase("launch");
    serve();
    open();
    const page = await screen.findByRole("region", { name: "This visit's page" });
    const seen = screen.getByRole("region", { name: "What was in the record that day" });
    expect(page.compareDocumentPosition(seen) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByRole("link", { name: "Back to the timeline" })).toHaveAttribute("href", `/cases/${CASE_A}/timeline`);
  });
});

describe("the page and the later notes", () => {
  test("shows the page the entry is on, beside the entry, from the picture the API streams", async () => {
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:page-118"), revokeObjectURL: vi.fn() }));
    try {
      inCase("launch");
      serve();
      open();
      const panel = await screen.findByRole("region", { name: "This visit's page" });
      await waitFor(() => expect(within(panel).getByRole("img", { name: "Page 118 of the record" })).toHaveAttribute("src", "blob:page-118"));
    } finally {
      forgetPages();
      vi.unstubAllGlobals();
    }
  });

  test("explains that the picture is only this visit's page and groups other bundle pages", async () => {
    inCase("launch");
    serve(
      consultation({
        visible: [
          entry({ fact_id: FACT_2, page_no: 118, summary: "On visit page" }),
          entry({ fact_id: "f5555555-5555-4555-8555-555555555555", page_no: 117 }),
          entry({ fact_id: "f6666666-6666-4666-8666-666666666666", page_no: 214 }),
          entry({ fact_id: "f7777777-7777-4777-8777-777777777777", page_no: 215 }),
        ],
      }),
    );
    open();
    const panel = await screen.findByRole("region", { name: "This visit's page" });
    expect(within(panel).getByText(/other pages in the bundle/i)).toBeInTheDocument();
    const seen = screen.getByRole("region", { name: "What was in the record that day" });
    expect(within(seen).getByRole("heading", { name: "On this page" })).toBeInTheDocument();
    expect(within(seen).getByText("From other pages (3)")).toBeInTheDocument();
  });

  test("folds a long unknown list closed by default", async () => {
    inCase("launch");
    const unknown = Array.from({ length: 4 }, (_, i) =>
      entry({
        fact_id: `f9000000-0000-4000-8000-00000000000${i}`,
        page_no: 150 + i,
        event_date: `2024-05-0${i + 1}`,
        available_at: null,
      }),
    );
    serve(consultation({ unknown }));
    const { user } = open();
    const region = await screen.findByRole("region", { name: "Not known when this arrived" });
    const fold = within(region).getByText(`We can't tell when 4 entries reached the ${String(casePack("launch").vocabulary.practice)}.`).closest("details")!;
    expect(fold).not.toHaveAttribute("open");
    await user.click(within(fold).getByText(`We can't tell when 4 entries reached the ${String(casePack("launch").vocabulary.practice)}.`));
    expect(fold).toHaveAttribute("open");
    expect(within(fold).getByText("p.150")).toBeInTheDocument();
  });

  test("lists later entries of the same kind without their words, and says if you have a note on one", async () => {
    inCase("launch");
    serve();
    open();
    const region = await screen.findByRole("region", { name: "Later entries of this kind" });
    expect(await within(region).findByText("8 August 2024 · Consultation")).toBeInTheDocument();
    expect(within(region).getByText("p.131")).toBeInTheDocument();
    expect(within(region).getByText("Hidden so you can judge this visit as it stood. Shown so you know it exists.")).toBeInTheDocument();
    expect(within(region).getByText("You have a note on it")).toBeInTheDocument();
  });
});

test("says when an entry was placed only by the kind of page the software took it for", async () => {
  inCase("launch");
  serve(consultation({ visible: [entry({ availability_basis: "software_label" })], unknown: [entry({ fact_id: "f5555555-5555-4555-8555-555555555555", page_no: 160, available_at: null, availability_basis: "not_known" })] }));
  open();
  const seen = await screen.findByRole("region", { name: "What was in the record that day" });
  expect(await within(seen).findByText("We think this is a result. Please check the page.")).toBeInTheDocument();
  const unknown = screen.getByRole("region", { name: "Not known when this arrived" });
  expect(within(unknown).queryByText(/We think this is/)).toBeNull();
});

test("when nothing is known to have arrived, it says what is not known and never that nothing had arrived (U-007)", async () => {
  inCase("launch");
  serve(consultation({ visible: [] }));
  open();
  const seen = await screen.findByRole("region", { name: "What was in the record that day" });
  expect(within(seen).getByText("We don't know when 1 entry arrived, so it is not placed here. It is listed below.")).toBeInTheDocument();
  expect(within(seen).queryByText(/Nothing had arrived/)).not.toBeInTheDocument();
});

test("with nothing at all to place or to list, it says nothing had arrived", async () => {
  inCase("launch");
  serve(consultation({ visible: [], unknown: [] }));
  open();
  expect(await screen.findByText("Nothing had arrived in the record by this day.")).toBeInTheDocument();
});

test("a visit a question names says so, never 'Not linked' (U-075)", async () => {
  inCase("launch");
  serve({ ...consultation({ question_numbers: [] }), named_by_numbers: [2] } as ReturnType<typeof consultation>);
  open();
  expect(await screen.findByText("Q2 mentions this date")).toBeInTheDocument();
  expect(screen.queryByText("Not linked to a question")).not.toBeInTheDocument();
});
