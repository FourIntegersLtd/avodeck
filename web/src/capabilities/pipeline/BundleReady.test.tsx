// Screen 08, Your bundle is ready: the bundle summary from the API, in the pack's source words and
// colours, with a card for each thing the expert should know. Runs under both pack sets.
import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { humanise } from "../../foundation/i18n";
import type { Schemas } from "../../foundation/platform-client";
import { formatDay } from "../../foundation/i18n/dates";
import { apiError, http, json, server, signedIn } from "../../test/api";
import { fixturePack, launchPack } from "../../test/fixtures";
import { axeViolations, renderAt } from "../../test/render";
import { CASE_ID, missingItem, packWords, summary, theCase, VIEWER_ACTIONS, missingList, documents } from "./testData";

const PATH = `/cases/${CASE_ID}/bundle`;

function mock(pack: Schemas["CasePack"], opts: { summary?: Partial<Schemas["BundleSummary"]>; item?: Schemas["Case"] } = {}) {
  signedIn({ pack });
  server.use(
    http.get(`/v1/cases/${CASE_ID}`, () => json(opts.item ?? theCase())),
    http.get(`/v1/cases/${CASE_ID}/bundle/summary`, () => json(summary(pack, opts.summary))),
    http.get(`/v1/cases/${CASE_ID}/missing-items`, () =>
      json(missingList([
          missingItem(),
          missingItem({ id: "m1000000-0000-4000-8000-000000000002", description: "Practice task list after January", status: "requested" }),
          missingItem({ id: "m1000000-0000-4000-8000-000000000003", description: "An item already received", status: "received" }),
        ])),
    ),
  );
}

const card = (text: string | RegExp | HTMLElement) => (text instanceof HTMLElement ? text : screen.getByText(text)).closest(".av-card") as HTMLElement;

describe.each([
  { name: "launch packs", pack: launchPack },
  { name: "fixture packs", pack: fixturePack },
])("Bundle ready under the $name", ({ pack }) => {
  const words = packWords(pack);
  const sources = pack.source_types as Array<{ key: string; colour: string }>;

  test("shows how many pages there are and where they came from, in the pack's words and colours", async () => {
    mock(pack);
    const { container } = renderAt(PATH);
    expect(await screen.findByRole("heading", { level: 1, name: "Your bundle is ready" })).toBeVisible();
    expect(screen.getByText("1,231 pages, numbered 1 to 1,231.")).toBeVisible();
    expect(screen.getByText("Grouped into piles by source. Page numbers follow the order you uploaded them. Each page keeps its number for good. Anything sent later is numbered after page 1,231.")).toBeVisible();
    const list = screen.getByRole("list", { name: "Where the pages came from" });
    const items = within(list).getAllByRole("listitem");
    expect(items).toHaveLength(sources.length);
    sources.forEach((s, i) => expect(items[i]).toHaveTextContent(words.sources[s.key] ?? humanise(s.key)));
    const fills = Array.from(container.querySelectorAll("svg rect")).map((r) => r.getAttribute("fill")?.toUpperCase());
    sources.forEach((s) => expect(fills).toContain(s.colour.toUpperCase()));
    expect(await axeViolations(container)).toEqual([]);
  });

  test("copies, pages that may belong to someone else, and pages we couldn't read each get a card", async () => {
    mock(pack);
    renderAt(PATH);
    const copies = card(await screen.findByText("We set aside 37 pages that are copies of other pages. They are still there if you want them."));
    expect(within(copies).getByRole("link", { name: "See them" })).toHaveAttribute("href", `/cases/${CASE_ID}/bundle/copies`);
    const other = card("4 pages may belong to someone else.");
    expect(other).toHaveTextContent("pages 412 to 415");
    expect(within(other).getByRole("link", { name: "Check them" })).toHaveAttribute("href", `/cases/${CASE_ID}/bundle/not-this-patient`);
    expect(card("31 pages we couldn't read.")).toHaveTextContent("Mostly handwriting and faint scans. We'll show you these one by one.");
  });

  test("recordings and pages in another language are listed", async () => {
    mock(pack);
    renderAt(PATH);
    const kept = card(await screen.findByText("1 voice recording and 1 page not in English."));
    expect(kept).toHaveTextContent("The recording is kept but not read.");
    expect(kept).toHaveTextContent("The page (p.903, Welsh) may need a certified translation.");
  });

  test("the card for kept recordings has the board's grey icon tile", async () => {
    mock(pack);
    renderAt(PATH);
    const kept = card(await screen.findByText("1 voice recording and 1 page not in English."));
    expect(kept.querySelector(".av-icon-tile--grey")).not.toBeNull();
  });

  test("what looks missing is listed, with the pack's words for asking", async () => {
    mock(pack);
    renderAt(PATH);
    const missing = card(await screen.findByText("2 things look missing"));
    expect(within(missing).getByText(/Colonoscopy report from September/)).toBeVisible();
    expect(within(missing).getByText(/Practice task list after January/)).toBeVisible();
    expect(within(missing).queryByText("An item already received")).toBeNull();
    expect(missing).toHaveTextContent("There is also 1 stretch of time with no records.");
    expect(within(missing).getByRole("link", { name: words.askLabel })).toHaveAttribute("href", `/cases/${CASE_ID}/bundle/ask`);
  });

  test("a file we couldn't open gets its own card, with the reason, and the way to ask for a readable copy", async () => {
    const [first, second] = summary(pack).documents as [Schemas["BundleSummary"]["documents"][number], Schemas["BundleSummary"]["documents"][number]];
    mock(pack, {
      summary: {
        documents: [
          first,
          { ...second, pages: 0, first_page_no: null, last_page_no: null, unreadable_reason: "locked" },
          { ...second, id: "d1000000-0000-4000-8000-000000000009", filename: "scan.pdf", pages: 0, first_page_no: null, last_page_no: null, unreadable_reason: "damaged" },
        ],
      },
    });
    renderAt(PATH);
    const files = card(await screen.findByText("2 files we couldn't open."));
    expect(files).toHaveTextContent("hospital-notes.pdf is password-protected.");
    expect(files).toHaveTextContent("scan.pdf looks damaged.");
    expect(files).toHaveTextContent("The other files are not affected.");
    expect(within(files).getByRole("link", { name: words.askLabel })).toHaveAttribute("href", `/cases/${CASE_ID}/bundle/ask`);
  });

  describe("when there are no pages yet", () => {
    const unreadable = (reason: string) =>
      documents().map((d) => ({ ...d, pages: 0, first_page_no: null, last_page_no: null, unreadable_reason: reason })) as unknown as Schemas["BundleSummary"]["documents"];
    const idle = (documents: Schemas["BundleSummary"]["documents"]) => ({ pages: 0, documents, by_source: [], versions: [], duplicates: 0, quarantine_suggestions: [], exhibits: [], foreign_language: [] });

    test("nothing uploaded: says so, offers to add the records, and never says ready", async () => {
      mock(pack, { summary: idle([]), item: theCase({ allowed_actions: [...VIEWER_ACTIONS, "case.upload"] }) });
      renderAt(PATH);
      expect(await screen.findByRole("heading", { level: 1, name: "Your patient records" })).toBeVisible();
      expect(screen.getByText("You haven't added the patient's records yet.")).toBeVisible();
      expect(screen.getByRole("link", { name: "Add the patient's records" })).toHaveAttribute("href", `/cases/${CASE_ID}/papers/add`);
      expect(screen.queryByText(/ready/i)).toBeNull();
      expect(screen.queryByRole("link", { name: "See how preparing is going" })).toBeNull();
    });

    test("nothing uploaded and no right to upload: a calm waiting notice, no button", async () => {
      mock(pack, { summary: idle([]), item: theCase({ allowed_actions: VIEWER_ACTIONS }) });
      renderAt(PATH);
      expect(await screen.findByText("Waiting for the records to be added")).toBeVisible();
      expect(screen.queryByRole("link", { name: "Add the patient's records" })).toBeNull();
    });

    test("uploaded but not finished: preparing heading and the preparing link", async () => {
      mock(pack, { summary: idle(documents().map((d) => ({ ...d, pages: 0, first_page_no: null, last_page_no: null })) as unknown as Schemas["BundleSummary"]["documents"]) });
      renderAt(PATH);
      expect(await screen.findByRole("heading", { level: 1, name: "Preparing your patient records" })).toBeVisible();
      expect(screen.getByRole("link", { name: "See how preparing is going" })).toHaveAttribute("href", `/cases/${CASE_ID}/preparing`);
      expect(screen.queryByRole("heading", { name: "Your bundle is ready" })).toBeNull();
    });

    test("a file with too many pages is listed with its own plain reason", async () => {
      const [first] = documents() as unknown as Array<Schemas["BundleSummary"]["documents"][number]>;
      const long = [
        { ...first!, pages: 0, first_page_no: null, last_page_no: null, unreadable_reason: "too_many_pages" },
      ] as unknown as Schemas["BundleSummary"]["documents"];
      mock(pack, { summary: idle(long) });
      renderAt(PATH);
      expect(await screen.findByText(`${first!.filename} is too long for us to open. Please ask for it in smaller parts.`)).toBeVisible();
    });

    test("one file we couldn't open and another still being prepared: still preparing, with the preparing link and the unopened card", async () => {
      const [first, second] = documents() as unknown as Array<Schemas["BundleSummary"]["documents"][number]>;
      const mixed = [
        { ...first!, pages: 0, first_page_no: null, last_page_no: null, unreadable_reason: null },
        { ...second!, pages: 0, first_page_no: null, last_page_no: null, unreadable_reason: "locked" },
      ] as unknown as Schemas["BundleSummary"]["documents"];
      mock(pack, { summary: idle(mixed) });
      renderAt(PATH);
      expect(await screen.findByRole("heading", { level: 1, name: "Preparing your patient records" })).toBeVisible();
      expect(screen.getByRole("link", { name: "See how preparing is going" })).toHaveAttribute("href", `/cases/${CASE_ID}/preparing`);
      expect(screen.getByText("1 file we couldn't open.")).toBeVisible();
      expect(screen.queryByRole("heading", { name: "We couldn't read your patient records" })).toBeNull();
    });

    test("uploaded but nothing readable: couldn't-read heading, the unopened card and an add action", async () => {
      mock(pack, { summary: idle(unreadable("damaged")), item: theCase({ allowed_actions: [...VIEWER_ACTIONS, "case.upload"] }) });
      renderAt(PATH);
      expect(await screen.findByRole("heading", { level: 1, name: "We couldn't read your patient records" })).toBeVisible();
      expect(screen.getByText("2 files we couldn't open.")).toBeVisible();
      expect(screen.getByRole("link", { name: "Add the patient's records" })).toBeVisible();
    });
  });

  test("the files table shows each file, its pages, how it was obtained and when it arrived", async () => {
    mock(pack);
    renderAt(PATH);
    const table = await screen.findByRole("table");
    const rows = within(table).getAllByRole("row");
    expect(rows[0]).toHaveTextContent("Where it came from");
    expect(rows[0]).toHaveTextContent("How it was obtained");
    expect(rows[1]).toHaveTextContent("practice-records.pdf");
    expect(rows[1]).toHaveTextContent("600");
    expect(rows[1]).toHaveTextContent("Subject access request");
    expect(rows[2]).toHaveTextContent("Not added");
  });

  describe("file details", () => {
    const docs = (): Schemas["BundleSummary"]["documents"] =>
      [
        { id: "d1000000-0000-4000-8000-0000000000a1", kind: "records", filename: "scan.pdf", pages: null, first_page_no: null, last_page_no: null, received_on: null, obtained_how: null, bundle_version: 1 },
        { id: "d1000000-0000-4000-8000-0000000000a2", kind: "letter", filename: "mrs-a-letter-of-instruction.pdf", pages: null, first_page_no: null, last_page_no: null, received_on: null, obtained_how: null, bundle_version: 1 },
      ] as unknown as Schemas["BundleSummary"]["documents"];
    const LETTER = "d1000000-0000-4000-8000-0000000000a2";

    test("a file that is not numbered says so; records without a count say not given", async () => {
      mock(pack, { summary: { documents: docs() } });
      renderAt(PATH);
      const rows = within(await screen.findByRole("table")).getAllByRole("row");
      expect(within(rows[1]!).getAllByRole("cell")[0]).toHaveTextContent("Not given");
      expect(within(rows[2]!).getAllByRole("cell")[0]).toHaveTextContent("Not numbered");
      expect(within(rows[2]!).getAllByText("Not added")).toHaveLength(2);
    });

    test("saving sends only what was typed, then shows the new values", async () => {
      mock(pack, { summary: { documents: docs() } });
      let body: unknown;
      server.use(http.patch(`/v1/cases/${CASE_ID}/documents/${LETTER}`, async ({ request }) => { body = await request.json(); return json({}); }));
      const { user } = renderAt(PATH);
      await user.click(await screen.findByRole("button", { name: "Add details for mrs-a-letter-of-instruction.pdf" }));
      await user.type(screen.getByLabelText("How it was obtained"), "By post");
      expect(screen.getByLabelText("How it was obtained")).toHaveAttribute("maxlength", "200");
      expect(screen.getByLabelText("Date received")).toBeVisible();
      await user.click(screen.getByRole("button", { name: "Save" }));
      await waitFor(() => expect(body).toEqual({ obtained_how: "By post" }));
    });

    test("How it was obtained gives an example", async () => {
      mock(pack, { summary: { documents: docs() } });
      const { user } = renderAt(PATH);
      await user.click(await screen.findByRole("button", { name: "Add details for mrs-a-letter-of-instruction.pdf" }));
      expect(screen.getByLabelText("How it was obtained")).toHaveAccessibleDescription(/^For example:/);
    });

    test("saving with both boxes empty says what to do and keeps the form", async () => {
      mock(pack, { summary: { documents: docs() } });
      const { user } = renderAt(PATH);
      await user.click(await screen.findByRole("button", { name: "Add details for mrs-a-letter-of-instruction.pdf" }));
      await user.click(screen.getByRole("button", { name: "Save" }));
      expect(await screen.findByRole("alert")).toHaveTextContent("Type the date you received them or how you got them, then save. Or choose Cancel.");
      expect(screen.getByLabelText("How it was obtained")).toBeVisible();
    });

    test("Not added and Add are read as two things", async () => {
      mock(pack, { summary: { documents: docs() } });
      renderAt(PATH);
      const add = await screen.findByRole("button", { name: "Add details for mrs-a-letter-of-instruction.pdf" });
      expect(add.closest("td")!.textContent).toBe("Not added Add");
    });

    test("a refused save shows plain words and keeps the form", async () => {
      mock(pack, { summary: { documents: docs() } });
      server.use(http.patch(`/v1/cases/${CASE_ID}/documents/${LETTER}`, () => apiError(403, "forbidden")));
      const { user } = renderAt(PATH);
      await user.click(await screen.findByRole("button", { name: "Add details for mrs-a-letter-of-instruction.pdf" }));
      await user.type(screen.getByLabelText("How it was obtained"), "By post");
      await user.click(screen.getByRole("button", { name: "Save" }));
      expect(await screen.findByRole("alert")).toBeVisible();
      expect(screen.getByLabelText("How it was obtained")).toHaveValue("By post");
    });

    test("cancel forgets what was typed", async () => {
      mock(pack, { summary: { documents: docs() } });
      const { user } = renderAt(PATH);
      const add = await screen.findByRole("button", { name: "Add details for mrs-a-letter-of-instruction.pdf" });
      await user.click(add);
      await user.type(screen.getByLabelText("How it was obtained"), "Wrong");
      await user.click(screen.getByRole("button", { name: "Cancel" }));
      await user.click(screen.getByRole("button", { name: "Add details for mrs-a-letter-of-instruction.pdf" }));
      expect(screen.getByLabelText("How it was obtained")).toHaveValue("");
    });

    test("a person who may not upload sees no buttons", async () => {
      mock(pack, { summary: { documents: docs() }, item: theCase({ allowed_actions: VIEWER_ACTIONS }) });
      renderAt(PATH);
      await screen.findByRole("table");
      expect(screen.queryByRole("button", { name: /Add details for/ })).toBeNull();
    });
  });

  test("later deliveries are listed with their page numbers", async () => {
    mock(pack, {
      summary: {
        versions: [
          { bundle_version: 1, documents: 2, pages: 1231, first_page_no: 1, last_page_no: 1231, added_at: "2026-10-02T09:00:00Z" },
          { bundle_version: 2, documents: 1, pages: 40, first_page_no: 1232, last_page_no: 1271, added_at: "2026-10-09T09:00:00Z" },
        ],
      },
    });
    renderAt(PATH);
    expect(await screen.findByText("Delivery 2: pages 1,232 to 1,271")).toBeVisible();
  });

  test("a delivery with no numbered pages never says pages 0 to 0", async () => {
    mock(pack, {
      summary: {
        versions: [
          { bundle_version: 1, documents: 2, pages: 1231, first_page_no: 1, last_page_no: 1231, added_at: "2026-10-02T09:00:00Z" },
          { bundle_version: 2, documents: 1, pages: 0, first_page_no: null, last_page_no: null, added_at: "2026-10-09T09:00:00Z" },
        ],
      },
    });
    renderAt(PATH);
    expect(await screen.findByText("Delivery 2: no pages numbered yet")).toBeVisible();
    expect(screen.queryByText(/pages 0 to 0/)).toBeNull();
  });

  test("asking comes after the list of what is missing", async () => {
    mock(pack);
    renderAt(PATH);
    const missing = card(await screen.findByText("2 things look missing"));
    const ask = within(missing).getByRole("link", { name: words.askLabel });
    const last = within(missing).getByText(/Practice task list after January/);
    expect(last.compareDocumentPosition(ask) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  test("Add opens the boxes with the first one ready to type in", async () => {
    const bare = documents().map((d) => ({ ...d, received_on: null, obtained_how: null })) as unknown as Schemas["BundleSummary"]["documents"];
    mock(pack, { item: theCase({ allowed_actions: [...VIEWER_ACTIONS, "case.upload"] }), summary: { documents: bare } });
    const { user } = renderAt(PATH);
    const table = await screen.findByRole("table");
    await user.click(within(table).getAllByRole("button", { name: /^Add details for/ })[0]!);
    expect(screen.getByLabelText("Date received")).toHaveFocus();
  });

  const openDate = async () => {
    const bare = documents().map((d) => ({ ...d, received_on: null, obtained_how: null })) as unknown as Schemas["BundleSummary"]["documents"];
    mock(pack, { item: theCase({ allowed_actions: [...VIEWER_ACTIONS, "case.upload"] }), summary: { documents: bare } });
    const { user } = renderAt(PATH);
    const table = await screen.findByRole("table");
    await user.click(within(table).getAllByRole("button", { name: /^Add details for/ })[0]!);
    return { user, box: screen.getByLabelText("Date received") };
  };

  test("a date received in the future is refused beside the box", async () => {
    server.use(http.patch(`/v1/cases/${CASE_ID}/documents/:id`, () => apiError(422, "invalid", { field: "received_on" })));
    const { user, box } = await openDate();
    await user.type(box, "2030-01-01");
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("That date is in the future. Enter the day you received these records.");
    expect(screen.getByLabelText("Date received")).toBeInTheDocument();
  });

  test("saving the date received says Saved", async () => {
    server.use(http.patch(`/v1/cases/${CASE_ID}/documents/:id`, () => json({ ...documents()[0], received_on: "2024-05-01" })));
    const { user, box } = await openDate();
    await user.type(box, "2024-05-01");
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Saved")).toHaveAttribute("role", "status");
  });

  test("every band of the stack says what its number counts", async () => {
    mock(pack, { summary: { by_source: [{ source_type: sources[0] ? (sources[0] as { key: string }).key : null, pages: 1200 }, { source_type: null, pages: 1 }] } });
    renderAt(PATH);
    const stack = await screen.findByRole("img", { name: "Where the pages came from" });
    expect(stack).toHaveTextContent("1 page");
  });

  test("each stack opens the reader at its first page", async () => {
    const key = (sources[0] as { key: string }).key;
    const by_source = [
      { source_type: key, pages: 1200, first_page_no: 4 },
      { source_type: null, pages: 1, first_page_no: 1 },
    ] as Schemas["BundleSummary"]["by_source"];
    mock(pack, { summary: { by_source } });
    const { container, user } = renderAt(PATH);
    const stack = await screen.findByRole("group", { name: "Where the pages came from" });
    expect(screen.getByText("Choose a source to open its first page.")).toBeVisible();
    expect(within(stack).getByRole("link", { name: /1 page.*Open at page 1$/ })).toHaveAttribute("href", `/cases/${CASE_ID}/read/1`);
    const first = within(stack).getByRole("link", { name: /1,200 pages.*Open at page 4$/ });
    expect(first).toHaveAttribute("href", `/cases/${CASE_ID}/read/4`);
    expect(await axeViolations(container)).toEqual([]);
    await user.click(first);
    await waitFor(() => expect(screen.queryByRole("group", { name: "Where the pages came from" })).toBeNull());
  });

  test("Start reading is the one main action", async () => {
    mock(pack);
    renderAt(PATH);
    const start = await screen.findByRole("link", { name: "Start reading" });
    expect(start).toHaveClass("av-button");
    expect(screen.getAllByRole("link").filter((l) => l.classList.contains("av-button") && !/--(secondary|quiet|danger)/.test(l.className))).toHaveLength(1);
  });

  test("with nothing to flag there are no cards for copies, other people's pages or missing items", async () => {
    mock(pack, { summary: { duplicates: 0, unreadable: 0, gaps: 0, missing_items: 0, quarantine_suggestions: [], exhibits: [], foreign_language: [] } });
    server.use(http.get(`/v1/cases/${CASE_ID}/missing-items`, () => json(missingList([]))));
    renderAt(PATH);
    await screen.findByText("1,231 pages, numbered 1 to 1,231.");
    expect(screen.queryByText(/are copies of other pages/)).toBeNull();
    expect(screen.queryByText(/may belong to someone else/)).toBeNull();
    expect(screen.queryByText(/look missing/)).toBeNull();
    expect(screen.queryByText(/couldn't read/)).toBeNull();
    expect(screen.queryByText(/couldn't open/)).toBeNull();
  });

  test("one copy is said as one, with no second line about it", async () => {
    mock(pack, { summary: { duplicates: 1 } });
    renderAt(PATH);
    expect(await screen.findByText("We set aside 1 page that is a copy of another page. It is still there if you want it.")).toBeVisible();
    expect(screen.queryByText("The same letter in two sets of records, for example.")).toBeNull();
  });

  test("a thing that looks missing is a sentence: the page that mentions it, its words and the date", async () => {
    mock(pack);
    server.use(
      http.get(`/v1/cases/${CASE_ID}/missing-items`, () =>
        json(missingList([missingItem(), missingItem({ id: "m1000000-0000-4000-8000-000000000009", description: "Practice task list", reference_date: null, citing_page_no: 7 })])),
      ),
    );
    renderAt(PATH);
    const day = formatDay("2024-09-24", pack.locale);
    expect(await screen.findByText(`Page 1,118 mentions “Colonoscopy report from September”, dated ${day}, but we couldn't find it in the records.`)).toBeVisible();
    expect(screen.getByText("Page 7 mentions “Practice task list”, but we couldn't find it in the records.")).toBeVisible();
  });

  test("someone who cannot write to the instructing party is not offered it", async () => {
    mock(pack, { item: theCase({ allowed_actions: VIEWER_ACTIONS }) });
    renderAt(PATH);
    await screen.findByText("2 things look missing");
    expect(screen.queryByRole("link", { name: words.askLabel })).toBeNull();
    expect(screen.queryByRole("link", { name: "Check them" })).toBeNull();
  });

  test("the sources are one tall stack of pages with a label and page count for each source", async () => {
    mock(pack);
    renderAt(PATH);
    await screen.findByRole("heading", { level: 1, name: "Your bundle is ready" });
    const stack = screen.getByRole("img", { name: "Where the pages came from" });
    expect(stack.tagName.toLowerCase()).toBe("svg");
    expect(stack.querySelectorAll("rect").length).toBeGreaterThanOrEqual(sources.length);
    const labels = within(screen.getByRole("list", { name: "Where the pages came from" })).getAllByRole("listitem");
    expect(labels).toHaveLength(sources.length);
    expect(labels[0]!.querySelector(".av-mono")).toHaveTextContent(/^[\d,]+$/);
  });

  test("each card has an icon tile, and the cards that need a look are amber notices", async () => {
    mock(pack);
    renderAt(PATH);
    const other = card(await screen.findByText("4 pages may belong to someone else."));
    expect(other.querySelector(".av-icon-tile--amber")).not.toBeNull();
    expect(other).toHaveClass("av-notice--amber");
    expect(card("We set aside 37 pages that are copies of other pages. They are still there if you want them.").querySelector(".av-icon-tile--mint")).not.toBeNull();
    expect(card("1,231 pages, numbered 1 to 1,231.").querySelector(".av-icon-tile")).not.toBeNull();
  });

  test("the files table has no heading above it, and Start reading carries an arrow", async () => {
    mock(pack);
    renderAt(PATH);
    await screen.findByRole("table");
    expect(screen.getByRole("heading", { name: "Your files" })).toHaveClass("av-visually-hidden");
    expect(screen.getByRole("link", { name: "Start reading" }).querySelector("svg")).not.toBeNull();
  });

  test("the unreadable card says what the pages mostly are", async () => {
    mock(pack);
    renderAt(PATH);
    expect(await screen.findByText("Mostly handwriting and faint scans. We'll show you these one by one.")).toBeVisible();
  });

  test("pages we turned the right way up are counted in plain words", async () => {
    mock(pack, { summary: { straightened: 3 } });
    renderAt(PATH);
    expect(await screen.findByText("3 pages turned the right way up.")).toBeVisible();
  });

  test("no card when no page was turned", async () => {
    mock(pack, { summary: { straightened: 0 } });
    renderAt(PATH);
    await screen.findByRole("table");
    expect(screen.queryByText(/turned the right way up/)).toBeNull();
  });
});
