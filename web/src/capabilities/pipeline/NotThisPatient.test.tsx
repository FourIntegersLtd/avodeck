// Screen 30, not this patient's record: pages the pipeline thinks belong to someone else. The named
// expert decides each one; set-aside pages can be undone until they are deleted. Both pack sets.
import { screen, waitFor, within } from "@testing-library/react";
import { act } from "react";
import { afterEach, describe, expect, test, vi } from "vitest";
import type { Schemas } from "../../foundation/platform-client";
import { apiError, http, HttpResponse, json, server, signedIn } from "../../test/api";
import { fixturePack, launchPack } from "../../test/fixtures";
import { axeViolations, renderAt } from "../../test/render";
import { CASE_ID, draft, EXPERT_ACTIONS, packWords, pageId, summary, THUMB, theCase } from "./testData";

const PATH = `/cases/${CASE_ID}/bundle/not-this-patient`;

type Q = Schemas["QuarantinePage"];
const suggested = (n: number): Q => ({ page_id: pageId(n), page_no: n, status: "suggested", reason: "identifiers_differ", job_id: null });

function mock(pack: Schemas["CasePack"], opts: { suggestions?: Q[]; quarantined?: Q[]; actions?: string[] } = {}) {
  signedIn({ pack });
  const party = packWords(pack).party;
  server.use(
    http.get(`/v1/cases/${CASE_ID}`, () => json(theCase({ instructing_party_type: party.key, allowed_actions: opts.actions ?? EXPERT_ACTIONS }))),
    http.get(`/v1/cases/${CASE_ID}/bundle/summary`, () =>
      json(summary(pack, { quarantine_suggestions: opts.suggestions ?? [412, 413, 414].map(suggested), quarantined: opts.quarantined ?? [] })),
    ),
    http.get(`/v1/cases/${CASE_ID}/pages/:pageNo/thumbnail`, () => new HttpResponse(THUMB, { headers: { "Content-Type": "image/jpeg" } })),
    http.get(`/v1/cases/${CASE_ID}/pages/:pageNo/image`, () => new HttpResponse(THUMB, { headers: { "Content-Type": "image/jpeg" } })),
  );
  return party;
}

const pageCard = (n: number) => screen.getByRole("heading", { name: `p.${n}` }).closest("li") as HTMLElement;

describe.each([
  { name: "launch packs", pack: launchPack },
  { name: "fixture packs", pack: fixturePack },
])("Not this patient under the $name", ({ pack }) => {
  const who = (pack.vocabulary as Record<string, string>).subject;

  test("never puts the case's private label where the person's name would be", async () => {
    mock(pack);
    renderAt(PATH);
    await screen.findByRole("button", { name: `Set aside 0 pages and draft the note` });
    expect(document.querySelector(".pl-quarantine-page")).not.toHaveTextContent("Mrs A");
  });
  test("says how many days pass before set-aside pages are deleted, from the pack", async () => {
    mock(pack);
    renderAt(PATH);
    const days = pack.quarantine_purge_days;
    await screen.findByRole("heading", { level: 1, name: "These pages may belong to someone else" });
    expect(screen.getByText(`After the note is sent, or after ${days} ${days === 1 ? "day" : "days"}. You can undo until then.`)).toBeVisible();
  });

  test("lists each page with its picture and why, and explains what setting aside does", async () => {
    const party = mock(pack);
    const { container } = renderAt(PATH);
    expect(await screen.findByRole("heading", { level: 1, name: "These pages may belong to someone else" })).toBeVisible();
    expect(screen.getByText(`The name or date of birth on them doesn't match the ${who}'s. Check each one. Nothing is hidden until you say so.`)).toBeVisible();
    const first = pageCard(412);
    expect(within(first).getByText("Different name")).toBeVisible();
    expect(within(first).getByRole("img", { name: "Page 412" })).toBeInTheDocument();
    expect(within(first).getByRole("button", { name: `Not the ${who}'s` })).toHaveAttribute("aria-pressed", "false");
    expect(within(first).getByRole("button", { name: `It is the ${who}'s` })).toBeVisible();
    expect(screen.getByRole("heading", { name: "What happens when you set them aside" })).toBeVisible();
    expect(screen.getByText(`The ${party.label} is told.`)).toBeVisible();
    expect(screen.getByText("Page numbers stay the same.")).toBeVisible();
    expect(screen.getByRole("link", { name: "Decide later" })).toHaveAttribute("href", `/cases/${CASE_ID}/bundle`);
    expect(screen.getByRole("button", { name: "Set aside 0 pages and draft the note" })).toBeDisabled();
    expect(await axeViolations(container)).toEqual([]);
  });

  test("setting pages aside confirms them, clears the rest, then drafts the note", async () => {
    mock(pack);
    const posted: Array<{ id: string; body: unknown }> = [];
    const deleted: string[] = [];
    server.use(
      http.post(`/v1/cases/${CASE_ID}/pages/:pageId/quarantine`, async ({ params, request }) => {
        posted.push({ id: String(params.pageId), body: await request.json() });
        return json({ ...suggested(412), page_id: String(params.pageId), status: "confirmed" });
      }),
      http.delete(`/v1/cases/${CASE_ID}/pages/:pageId/quarantine`, ({ params }) => {
        deleted.push(String(params.pageId));
        return json({ ...suggested(414), status: "dismissed" });
      }),
      http.post(`/v1/cases/${CASE_ID}/instructing-party-requests/draft`, () => json(draft({ label: packWords(pack).askLabel }))),
    );
    const { user, router } = renderAt(PATH);
    await user.click(within(await screen.findByRole("heading", { name: "p.412" }).then((h) => h.closest("li")!)).getByRole("button", { name: `Not the ${who}'s` }));
    await user.click(within(pageCard(413)).getByRole("button", { name: `Not the ${who}'s` }));
    await user.click(within(pageCard(414)).getByRole("button", { name: `It is the ${who}'s` }));
    expect(within(pageCard(412)).getByRole("button", { name: `Not the ${who}'s` })).toHaveAttribute("aria-pressed", "true");
    await user.click(screen.getByRole("button", { name: "Set aside 2 pages and draft the note" }));
    await waitFor(() => expect(router.state.location.pathname).toBe(`/cases/${CASE_ID}/bundle/ask`));
    expect(posted.map((p) => p.id).sort()).toEqual([pageId(412), pageId(413)]);
    expect(posted[0]!.body).toEqual({ reason: "identifiers_differ" });
    expect(deleted).toEqual([pageId(414)]);
  });

  test("saying every page is the patient's saves the choices and goes back to the bundle", async () => {
    mock(pack, { suggestions: [suggested(412)] });
    server.use(http.delete(`/v1/cases/${CASE_ID}/pages/:pageId/quarantine`, () => json({ ...suggested(412), status: "dismissed" })));
    const { user, router } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: `It is the ${who}'s` }));
    await user.click(screen.getByRole("button", { name: "Save my choices" }));
    await waitFor(() => expect(router.state.location.pathname).toBe(`/cases/${CASE_ID}/bundle`));
  });

  test("a page already set aside can be undone", async () => {
    mock(pack, { suggestions: [], quarantined: [{ ...suggested(415), status: "confirmed" }] });
    server.use(http.delete(`/v1/cases/${CASE_ID}/pages/${pageId(415)}/quarantine`, () => json({ ...suggested(415), status: "undone" })));
    const { user } = renderAt(PATH);
    const card = await screen.findByRole("heading", { name: "p.415" }).then((h) => h.closest("li")!);
    expect(within(card).getByText("Set aside")).toBeVisible();
    await user.click(within(card).getByRole("button", { name: "Undo" }));
    expect(await within(pageCard(415)).findByText("Back in the bundle.")).toBeVisible();
  });

  test("a page that has already been deleted cannot be brought back, and it says so", async () => {
    mock(pack, { suggestions: [], quarantined: [{ ...suggested(415), status: "confirmed" }] });
    server.use(http.delete(`/v1/cases/${CASE_ID}/pages/${pageId(415)}/quarantine`, () => apiError(409, "conflict")));
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: "Undo" }));
    expect(await screen.findByText("This page has been deleted, so it can't be brought back.")).toBeVisible();
  });

  test("only the named expert decides; others see the pages without the choices", async () => {
    mock(pack, { actions: ["case.view_metadata", "case.view_content", "page.quarantine"] });
    renderAt(PATH);
    expect(await screen.findByText("Only the named expert can decide about these pages.")).toBeVisible();
    expect(screen.queryByRole("button", { name: `Not the ${who}'s` })).toBeNull();
    expect(screen.queryByRole("button", { name: /Set aside/ })).toBeNull();
  });

  test("with nothing to check it says so", async () => {
    mock(pack, { suggestions: [] });
    renderAt(PATH);
    expect(await screen.findByText("No pages are waiting to be checked.")).toBeVisible();
  });

  test("page numbers use the shared page reference and the screen has a way back", async () => {
    const { container } = (mock(pack), renderAt(PATH));
    await waitFor(() => expect(container.querySelectorAll(".av-page-ref").length).toBeGreaterThan(0));
    expect(screen.getByRole("link", { name: "Your bundle" })).toHaveAttribute("href", `/cases/${CASE_ID}/bundle`);
  });

  test("?page= adds exactly that page so the expert can say it is not the patient's", async () => {
    mock(pack, { suggestions: [] });
    const posted: string[] = [];
    server.use(
      http.get(`/v1/cases/${CASE_ID}/pages/7`, () => json({ page_id: pageId(7), page_no: 7 })),
      http.post(`/v1/cases/${CASE_ID}/pages/:pageId/quarantine`, ({ params }) => {
        posted.push(String(params.pageId));
        return json({ ...suggested(7), status: "confirmed" });
      }),
      http.post(`/v1/cases/${CASE_ID}/instructing-party-requests/draft`, () => json(draft({ label: packWords(pack).askLabel }))),
    );
    const { user } = renderAt(`${PATH}?page=7`);
    await user.click(within(await screen.findByRole("heading", { name: "p.7" }).then((h) => h.closest("li")!)).getByRole("button", { name: `Not the ${who}'s` }));
    await user.click(screen.getByRole("button", { name: "Set aside 1 page and draft the note" }));
    await waitFor(() => expect(posted).toEqual([pageId(7)]));
  });

  test("?page= page set aside sends a reason code the server accepts, not an empty one", async () => {
    mock(pack, { suggestions: [] });
    const reasons: unknown[] = [];
    server.use(
      http.get(`/v1/cases/${CASE_ID}/pages/7`, () => json({ page_id: pageId(7), page_no: 7 })),
      http.post(`/v1/cases/${CASE_ID}/pages/:pageId/quarantine`, async ({ request }) => {
        reasons.push(((await request.json()) as { reason: unknown }).reason);
        return json({ ...suggested(7), status: "confirmed" });
      }),
      http.post(`/v1/cases/${CASE_ID}/instructing-party-requests/draft`, () => json(draft({ label: packWords(pack).askLabel }))),
    );
    const { user } = renderAt(`${PATH}?page=7`);
    await user.click(within(await screen.findByRole("heading", { name: "p.7" }).then((h) => h.closest("li")!)).getByRole("button", { name: `Not the ${who}'s` }));
    await user.click(screen.getByRole("button", { name: "Set aside 1 page and draft the note" }));
    await waitFor(() => expect(reasons).toHaveLength(1));
    expect(String(reasons[0])).toMatch(/^[a-z_]{1,40}$/);
  });

  test("?page= page kept as the patient's is not dismissed on the server: there is no suggestion to dismiss", async () => {
    mock(pack, { suggestions: [] });
    let deleted = false;
    server.use(
      http.get(`/v1/cases/${CASE_ID}/pages/7`, () => json({ page_id: pageId(7), page_no: 7 })),
      http.delete(`/v1/cases/${CASE_ID}/pages/:pageId/quarantine`, () => ((deleted = true), apiError(404, "not_found"))),
    );
    const { user, router } = renderAt(`${PATH}?page=7`);
    await user.click(within(await screen.findByRole("heading", { name: "p.7" }).then((h) => h.closest("li")!)).getByRole("button", { name: `It is the ${who}'s` }));
    await user.click(screen.getByRole("button", { name: "Save my choices" }));
    await waitFor(() => expect(router.state.location.pathname).toBe(`/cases/${CASE_ID}/bundle`));
    expect(deleted).toBe(false);
  });

  test("?page= for a page already listed does not add it twice and fetches nothing", async () => {
    mock(pack);
    let fetched = false;
    server.use(http.get(`/v1/cases/${CASE_ID}/pages/412`, () => ((fetched = true), json({ page_id: pageId(412), page_no: 412 }))));
    renderAt(`${PATH}?page=412`);
    await screen.findByRole("heading", { name: "p.412" });
    expect(screen.getAllByRole("heading", { name: "p.412" })).toHaveLength(1);
    expect(fetched).toBe(false);
  });

  test("each page waiting shows the whole page, large enough to read, beside its choice", async () => {
    mock(pack, { suggestions: [suggested(412)], quarantined: [{ ...suggested(413), status: "confirmed" }] });
    const asked: string[] = [];
    server.use(
      http.get(`/v1/cases/${CASE_ID}/pages/:pageNo/image`, ({ params }) => (asked.push(String(params.pageNo)), new HttpResponse(THUMB, { headers: { "Content-Type": "image/jpeg" } }))),
      http.get(`/v1/cases/${CASE_ID}/pages/413/image`, () => apiError(404, "not_found")),
    );
    renderAt(PATH);
    await screen.findByRole("heading", { level: 1, name: "These pages may belong to someone else" });
    const first = pageCard(412);
    const picture = first.querySelector(".pl-pagecard__picture") as HTMLElement;
    const decide = first.querySelector(".pl-pagecard__decide") as HTMLElement;
    await waitFor(() => expect(within(picture).getByRole("img", { name: "Page 412" }).tagName).toBe("IMG"));
    expect(asked).toContain("412");
    expect(within(decide).getByRole("button", { name: `Not the ${who}'s` })).toBeVisible();
    // A page already set aside has no full picture any more; its small one still shows.
    await waitFor(() => expect(within(pageCard(413)).getByRole("img", { name: "Page 413" }).tagName).toBe("IMG"));
  });

  test("the pages sit in a grid, a chosen answer is pressed and the explanation is one card under the grid", async () => {
    mock(pack);
    const { container, user } = renderAt(PATH);
    await screen.findByRole("heading", { level: 1, name: "These pages may belong to someone else" });
    expect(container.querySelector(".pl-grid")).not.toBeNull();
    expect(container.querySelector(".pl-grid ~ .pl-explain-card")).not.toBeNull();
    const first = pageCard(412);
    await user.click(within(first).getByRole("button", { name: `Not the ${who}'s` }));
    expect(within(first).getByRole("button", { name: `Not the ${who}'s` })).toHaveAttribute("aria-pressed", "true");
    await user.click(within(first).getByRole("button", { name: `It is the ${who}'s` }));
    expect(within(first).getByRole("button", { name: `It is the ${who}'s` })).toHaveAttribute("aria-pressed", "true");
  });
});

describe("Not this patient, a page that cannot be opened", () => {
  const FIND = `/v1/cases/${CASE_ID}/pages/:pageNo`;

  test("an unknown page number says it could not be found, and the empty state names the page", async () => {
    mock(launchPack, { suggestions: [] });
    server.use(http.get(FIND, () => apiError(404, "not_found")));
    renderAt(`${PATH}?page=999`);
    expect(await screen.findByText("We couldn't find page 999.")).toBeVisible();
    expect(screen.getByText("Page 999 is not waiting to be checked.")).toBeVisible();
  });

  test("a failed lookup shows a real error, not silence", async () => {
    mock(launchPack, { suggestions: [] });
    server.use(http.get(FIND, () => apiError(500, "server_error")));
    renderAt(`${PATH}?page=412`);
    expect(await screen.findByText("Something went wrong. Please try again.")).toBeVisible();
  });
});

// The server records a page as opened when it sends its full picture, and the report says which pages were opened.
describe("The full picture is asked for only when its page is in view", () => {
  type Hit = Partial<IntersectionObserverEntry>;
  const watched = new Map<string, (hit: Hit) => void>();

  class FakeObserver {
    constructor(private cb: IntersectionObserverCallback) {}
    observe(el: Element) {
      const name = el.getAttribute("alt") ?? el.getAttribute("aria-label") ?? "";
      watched.set(name, (hit) => act(() => this.cb([{ target: el, ...hit } as IntersectionObserverEntry], this as unknown as IntersectionObserver)));
    }
    unobserve() {}
    disconnect() {}
  }

  afterEach(() => {
    watched.clear();
    vi.unstubAllGlobals();
  });

  async function open() {
    vi.stubGlobal("IntersectionObserver", FakeObserver);
    const pages = Array.from({ length: 12 }, (_, i) => 401 + i);
    mock(launchPack, { suggestions: pages.map(suggested) });
    const full: string[] = [];
    server.use(
      http.get(`/v1/cases/${CASE_ID}/pages/:pageNo/image`, ({ params }) => (full.push(String(params.pageNo)), new HttpResponse("full", { headers: { "Content-Type": "image/jpeg" } }))),
    );
    renderAt(PATH);
    await screen.findByRole("heading", { level: 1, name: "These pages may belong to someone else" });
    // every page shows its small picture meanwhile
    await waitFor(() => expect(pages.map((n) => screen.getByRole("img", { name: `Page ${n}` }).tagName)).toEqual(pages.map(() => "IMG")));
    return full;
  }
  const src = (n: number) => screen.getByRole("img", { name: `Page ${n}` }).getAttribute("src");

  test("twelve pages waiting: none is asked for until it is seen, then only that one, once", async () => {
    const full = await open();
    expect(full).toEqual([]);
    const small = src(403);
    watched.get("Page 403")!({ isIntersecting: true, intersectionRatio: 0.7 });
    await waitFor(() => expect(src(403)).not.toBe(small));
    watched.get("Page 403")!({ isIntersecting: true, intersectionRatio: 1 });
    expect(full).toEqual(["403"]);
    expect(src(404)).toBe(small);
  });

  test("the edge of a page at the bottom of the screen is not the page seen; one that fills most of the screen is", async () => {
    const full = await open();
    watched.get("Page 402")!({ isIntersecting: false, intersectionRatio: 0 });
    watched.get("Page 402")!({ isIntersecting: true, intersectionRatio: 0.1, intersectionRect: { height: 80 } as DOMRectReadOnly, rootBounds: { height: 800 } as DOMRectReadOnly });
    watched.get("Page 405")!({ isIntersecting: true, intersectionRatio: 0.4, intersectionRect: { height: 600 } as DOMRectReadOnly, rootBounds: { height: 800 } as DOMRectReadOnly });
    await waitFor(() => expect(full).toEqual(["405"]));
  });
});
