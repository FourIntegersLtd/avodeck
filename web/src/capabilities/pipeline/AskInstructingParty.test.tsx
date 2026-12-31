// Screen 08b, ask the instructing party for what's missing: the API drafts the email from the pack's
// wording; the expert edits it, it is noted in the case record, and their own email opens with it.
import { screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";
import type { Schemas } from "../../foundation/platform-client";
import { apiError, http, json, server, signedIn } from "../../test/api";
import { fixturePack, launchPack } from "../../test/fixtures";
import { axeViolations, renderAt } from "../../test/render";
import { formatDay } from "../../foundation/i18n/dates";
import { mail } from "../../foundation/lib/mail";
import { CASE_ID, draft, packWords, pageId, summary, theCase } from "./testData";

const PATH = `/cases/${CASE_ID}/bundle/ask`;
const MAILTO = "mailto:?subject=Records&body=Please";

afterEach(() => vi.restoreAllMocks());

function mock(pack: Schemas["CasePack"]) {
  signedIn({ pack });
  const label = packWords(pack).askLabel;
  server.use(
    http.get(`/v1/cases/${CASE_ID}`, () => json(theCase())),
    http.post(`/v1/cases/${CASE_ID}/instructing-party-requests/draft`, () => json(draft({ label }))),
    http.get(`/v1/cases/${CASE_ID}/bundle/summary`, () =>
      json(
        summary(pack, {
          quarantined: [
            { page_id: pageId(412), page_no: 412, status: "confirmed", reason: "identifiers_differ", job_id: null },
            { page_id: pageId(413), page_no: 413, status: "undone", reason: "identifiers_differ", job_id: null },
          ],
        }),
      ),
    ),
  );
  return label;
}

describe.each([
  { name: "launch packs", pack: launchPack },
  { name: "fixture packs", pack: fixturePack },
])("Ask the instructing party under the $name", ({ pack }) => {
  test("shows the drafted email under the pack's words, and says patient details are left out", async () => {
    const label = mock(pack);
    const { container } = renderAt(PATH);
    expect(await screen.findByRole("heading", { level: 1, name: `${label} for what's missing` })).toBeVisible();
    expect(screen.getByText("We've written it for you. Change anything you like, then send it from your own email.")).toBeVisible();
    expect(await screen.findByText("Records needed - Mrs A")).toBeVisible();
    expect(screen.getByText(/Colonoscopy report from September/)).toBeVisible();
    expect(screen.getByText("Patient details are left out. Page numbers are from your bundle.")).toBeVisible();
    expect(screen.getByRole("heading", { name: "What happens next" })).toBeVisible();
    expect(screen.getByText("When the records arrive, add them to the case. They're numbered after page 1,231, so nothing you've already read moves.")).toBeVisible();
    expect(screen.getByRole("link", { name: "Your bundle" })).toHaveAttribute("href", `/cases/${CASE_ID}/bundle`);
    expect(await axeViolations(container)).toEqual([]);
  });

  test("lists the files we couldn't open, which the email asks a readable copy of", async () => {
    mock(pack);
    server.use(
      http.post(`/v1/cases/${CASE_ID}/instructing-party-requests/draft`, () =>
        json(draft({ unreadable_document_ids: ["d1000000-0000-4000-8000-000000000002"], unreadable_document_names: ["hospital-notes.pdf"] })),
      ),
    );
    renderAt(PATH);
    const heading = await screen.findByRole("heading", { name: "Files we couldn't open" });
    const section = heading.closest("section") as HTMLElement;
    expect(section).toHaveTextContent("hospital-notes.pdf");
    expect(section).toHaveTextContent("The email asks for a readable copy of each.");
  });

  test("opening the email notes a draft only; the request is recorded when the expert says it was sent", async () => {
    mock(pack);
    const posted: Array<Record<string, unknown>> = [];
    server.use(
      http.post(`/v1/cases/${CASE_ID}/instructing-party-requests`, async ({ request }) => {
        posted.push((await request.json()) as Record<string, unknown>);
        return json({ id: "r1", mailto: MAILTO }, 201);
      }),
    );
    const open = vi.spyOn(mail, "open").mockImplementation(() => {});
    const { user, container } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: "Edit the email" }));
    await user.type(screen.getByLabelText("To"), "records@example.test");
    const subject = screen.getByLabelText("Subject");
    await user.clear(subject);
    await user.type(subject, "Records for Mrs A");
    expect(await axeViolations(container)).toEqual([]);
    await user.click(screen.getByRole("button", { name: "Send from my email" }));
    expect(await screen.findByText("Your email is open, ready to send. We've noted that you opened a draft, not that it was sent.")).toBeVisible();
    expect(open).toHaveBeenCalledWith(MAILTO);
    const content = {
      to: "records@example.test",
      subject: "Records for Mrs A",
      body: draft().body,
      missing_item_ids: draft().missing_item_ids,
      clearer_copy_page_ids: draft().clearer_copy_page_ids,
      quarantined_page_ids: [pageId(412)],
    };
    expect(posted).toEqual([{ ...content, sent: false }]);
    await user.click(screen.getByRole("button", { name: "I've sent it" }));
    expect(await screen.findByText("We've noted in your case record that you sent the request.")).toBeVisible();
    expect(posted.at(-1)).toEqual({ ...content, sent: true });
    expect(open).toHaveBeenCalledTimes(1);
  });

  test.each([
    { nothing_to_ask: false },
    { nothing_to_ask: true },
  ])("an email opened earlier and not confirmed comes back with I've sent it (nothing to ask: $nothing_to_ask)", async ({ nothing_to_ask }) => {
    mock(pack);
    const kept = {
      to: "records@example.test",
      subject: "Records, please",
      body: "My own wording of the email.",
      missing_item_ids: draft().missing_item_ids,
      clearer_copy_page_ids: draft().clearer_copy_page_ids,
      quarantined_page_ids: [pageId(412)],
      extension: false,
    };
    const posted: Array<Record<string, unknown>> = [];
    server.use(
      http.post(`/v1/cases/${CASE_ID}/instructing-party-requests/draft`, () => json({ ...draft({ nothing_to_ask }), opened: kept })),
      http.post(`/v1/cases/${CASE_ID}/instructing-party-requests`, async ({ request }) => {
        posted.push((await request.json()) as Record<string, unknown>);
        return json({ id: "r1", mailto: MAILTO }, 201);
      }),
    );
    const { user } = renderAt(PATH);
    expect(await screen.findByText("You opened this email but haven't told us you sent it.")).toBeVisible();
    if (!nothing_to_ask) {
      expect(screen.getByText("My own wording of the email.")).toBeVisible();
      expect(screen.getByLabelText("To")).toHaveValue("records@example.test");
    }
    await user.click(screen.getByRole("button", { name: "I've sent it" }));
    expect(await screen.findByText("We've noted in your case record that you sent the request.")).toBeVisible();
    expect(posted).toEqual([{ ...kept, sent: true }]);
    expect(screen.queryByRole("button", { name: "I've sent it" })).toBeNull();
  });

  test("with nothing to ask for there is no draft and no send button", async () => {
    mock(pack);
    server.use(
      http.post(`/v1/cases/${CASE_ID}/instructing-party-requests/draft`, () =>
        json(draft({ nothing_to_ask: true, missing_item_ids: [], clearer_copy_page_ids: [], clearer_copy_page_nos: [] })),
      ),
    );
    const { container } = renderAt(PATH);
    expect(await screen.findByText("There's nothing to ask for. No records appear to be missing and no pages need a clearer copy.")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Send from my email" })).toBeNull();
    expect(screen.queryByText("Records needed - Mrs A")).toBeNull();
    expect(screen.queryByText("We've written it for you. Change anything you like, then send it from your own email.")).toBeNull();
    expect(screen.getByRole("link", { name: "Your bundle" })).toHaveAttribute("href", `/cases/${CASE_ID}/bundle`);
    expect(await axeViolations(container)).toEqual([]);
  });

  test("an address the API refuses asks the expert to check it", async () => {
    mock(pack);
    server.use(http.post(`/v1/cases/${CASE_ID}/instructing-party-requests`, () => apiError(422, "validation_error")));
    const open = vi.spyOn(mail, "open").mockImplementation(() => {});
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: "Edit the email" }));
    await user.type(screen.getByLabelText("To"), "not-an-address");
    await user.click(screen.getByRole("button", { name: "Send from my email" }));
    expect(await screen.findByText("Please check the email address and the message.")).toBeVisible();
    expect(open).not.toHaveBeenCalled();
  });

  test("Copy the text puts the subject and message on the clipboard", async () => {
    mock(pack);
    const { user } = renderAt(PATH);
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    await user.click(await screen.findByRole("button", { name: "More" }));
    await user.click(await screen.findByRole("menuitem", { name: "Copy the text" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(`Records needed - Mrs A\n\n${draft().body}`));
    expect(await screen.findByText("Copied.")).toBeVisible();
  });

  test("a draft that cannot be made shows the shared error", async () => {
    mock(pack);
    server.use(http.post(`/v1/cases/${CASE_ID}/instructing-party-requests/draft`, () => apiError(500, "server_error")));
    renderAt(PATH);
    expect(await screen.findByRole("button", { name: "Try again" })).toBeVisible();
  });

  test("shows who it is from and the To field without pressing Edit", async () => {
    mock(pack);
    renderAt(PATH);
    expect(await screen.findByText("Dr Jane Morgan \u00b7 your usual email")).toBeVisible();
    expect(screen.getByLabelText("To")).toBeVisible();
    expect(screen.queryByText("Need more time?")).toBeNull();
  });

  test("offers more time with the due date and the pack's day count, and asks the draft to add the line when ticked", async () => {
    signedIn({ pack });
    const asked: Array<Record<string, unknown>> = [];
    const extension = { days: 14, due_date: "2026-11-30", after_date: "2026-11-16" };
    server.use(
      http.get(`/v1/cases/${CASE_ID}`, () => json(theCase())),
      http.post(`/v1/cases/${CASE_ID}/instructing-party-requests/draft`, async ({ request }) => {
        const sent = (await request.json()) as Record<string, unknown>;
        asked.push(sent);
        return json(draft({ extension, body: sent.extension ? "Body with the extra line" : "Body without it" }));
      }),
      http.get(`/v1/cases/${CASE_ID}/bundle/summary`, () => json(summary(pack))),
    );
    const { user } = renderAt(PATH);
    expect(await screen.findByText("Need more time?")).toBeVisible();
    expect(screen.getByText(`Your report is due ${formatDay("2026-11-30", pack.locale)}. If the records arrive late, you may need more time.`)).toBeVisible();
    expect(await screen.findByText("Body without it")).toBeVisible();
    await user.click(screen.getByRole("checkbox", { name: `Add a line asking for 14 more days if they arrive after ${formatDay("2026-11-16", pack.locale)}` }));
    expect(await screen.findByText("Body with the extra line")).toBeVisible();
    expect(asked.at(-1)).toEqual({ extension: true });
  });

  test("while the email is being edited the more-time box is off and says why", async () => {
    signedIn({ pack });
    const extension = { days: 14, due_date: "2026-11-30", after_date: "2026-11-16" };
    server.use(
      http.get(`/v1/cases/${CASE_ID}`, () => json(theCase())),
      http.post(`/v1/cases/${CASE_ID}/instructing-party-requests/draft`, () => json(draft({ extension }))),
      http.get(`/v1/cases/${CASE_ID}/bundle/summary`, () => json(summary(pack))),
    );
    const { user } = renderAt(PATH);
    const box = await screen.findByRole("checkbox", { name: /^Add a line asking for 14 more days/ });
    expect(box).toBeEnabled();
    expect(screen.queryByText("Press Done editing first, then tick this box.")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Edit the email" }));
    expect(box).toBeDisabled();
    expect(screen.getByText("Press Done editing first, then tick this box.")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Done editing" }));
    expect(box).toBeEnabled();
  });

  test("ticking the more-time box after editing asks first, and keeping my wording keeps it", async () => {
    signedIn({ pack });
    const extension = { days: 14, due_date: "2026-11-30", after_date: "2026-11-16" };
    server.use(
      http.get(`/v1/cases/${CASE_ID}`, () => json(theCase())),
      http.post(`/v1/cases/${CASE_ID}/instructing-party-requests/draft`, async ({ request }) => {
        const sent = (await request.json()) as Record<string, unknown>;
        return json(draft({ extension, body: sent.extension ? "Body with the extra line" : "Body without it" }));
      }),
      http.get(`/v1/cases/${CASE_ID}/bundle/summary`, () => json(summary(pack))),
    );
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: "Edit the email" }));
    const message = screen.getByRole("textbox", { name: "Message" });
    await user.clear(message);
    await user.type(message, "My own words");
    await user.click(screen.getByRole("button", { name: "Done editing" }));
    const box = screen.getByRole("checkbox", { name: /^Add a line asking for 14 more days/ });

    await user.click(box);
    expect(await screen.findByRole("dialog")).toHaveTextContent("Adding or removing this line writes the email again, without your changes.");
    await user.click(screen.getByRole("button", { name: "Keep my wording" }));
    expect(screen.getByText("My own words")).toBeVisible();
    expect(box).not.toBeChecked();

    await user.click(box);
    await user.click(await screen.findByRole("button", { name: "Write it again" }));
    expect(await screen.findByText("Body with the extra line")).toBeVisible();
    expect(box).toBeChecked();
  });

  test("opens as a read-only email with To, From and Subject rows; the fields come with Edit the email", async () => {
    mock(pack);
    const { user } = renderAt(PATH);
    expect(await screen.findByText("Records needed - Mrs A")).toBeVisible();
    expect(screen.queryByRole("textbox", { name: "Message" })).toBeNull();
    expect(screen.queryByRole("textbox", { name: "Subject" })).toBeNull();
    expect(screen.getByText("From")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Edit the email" }));
    expect(screen.getByRole("textbox", { name: "Message" })).toBeVisible();
    expect(screen.getByRole("textbox", { name: "Subject" })).toBeVisible();
    expect(screen.getByRole("textbox", { name: "To" })).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Done editing" }));
    expect(screen.queryByRole("textbox", { name: "Message" })).toBeNull();
  });

  test("what happens next is ticked, and Send from my email carries an arrow", async () => {
    mock(pack);
    renderAt(PATH);
    const next = (await screen.findByRole("heading", { name: "What happens next" })).closest("section")!;
    const items = within(next).getAllByRole("listitem");
    expect(items).toHaveLength(3);
    items.forEach((li) => expect(li.querySelector("svg")).not.toBeNull());
    expect(screen.getByRole("button", { name: "Send from my email" }).querySelector("svg")).not.toBeNull();
  });
});

describe("Ask the instructing party, the reasons the API gives", () => {
  test("a page or item that has gone from the bundle says so, with a way back to the bundle", async () => {
    mock(launchPack);
    server.use(http.post(`/v1/cases/${CASE_ID}/instructing-party-requests`, () => apiError(404, "not_found")));
    vi.spyOn(mail, "open").mockImplementation(() => {});
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: "Send from my email" }));
    expect(await screen.findByText("One of the pages or items in this note is no longer in your bundle. Go back to your bundle and write the note again.")).toBeVisible();
    expect(screen.getAllByRole("link", { name: "Your bundle" }).length).toBeGreaterThan(1);
  });

  test("a request that cannot be drafted because it is not allowed says so", async () => {
    mock(launchPack);
    server.use(http.post(`/v1/cases/${CASE_ID}/instructing-party-requests`, () => apiError(409, "conflict")));
    vi.spyOn(mail, "open").mockImplementation(() => {});
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: "Send from my email" }));
    expect(await screen.findByText("That can't be done in the bundle's current state. Reload your bundle and try again.")).toBeVisible();
  });
});
