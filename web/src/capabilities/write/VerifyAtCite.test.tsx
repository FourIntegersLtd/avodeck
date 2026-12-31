// S15 with the flag `verify_at_cite` on: a finding not yet checked is checked at the moment it is cited. The
// "Check and cite" box shows the finding beside the page and its words; "Yes, this is right - use it" checks it
// (the reader's own route) and then puts the marker in. The server still refuses an unchecked finding. Flag off:
// the picker as it was.
import { screen, waitFor, within } from "@testing-library/react";
import { HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { forgetPages } from "../../foundation/lib/pageImageCache";
import { http, json, server } from "../../test/api";
import { CASE_A } from "../../test/fixtures";
import { axeViolations, renderAt } from "../../test/render";
import { chip, FACT_3, ok, opinionOut, PAGE_2, Q1, serve, suggestedFact, workspace, seen } from "./testing";

const url = `/cases/${CASE_A}/opinion?q=${Q1}`;
const CONFIRM = "Yes, this is right — use it";
const JPEG = new Uint8Array([0xff, 0xd8, 0xff, 0xd9]);

beforeEach(() => {
  forgetPages();
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:page"), revokeObjectURL: vi.fn() }));
});
afterEach(() => vi.useRealTimers());

function flag(on: boolean) {
  server.use(http.get("/v1/feature-flags", () => json({ flags: { verify_at_cite: on } })));
}

/** The page's picture and words (the reader's routes), and a stand-in for the check route that records the order of calls. */
function reader(sent: string[], over: { status?: number; verified?: Record<string, unknown> } = {}) {
  server.use(
    http.get("/v1/cases/:caseId/pages/:n/image", () => new HttpResponse(JPEG, { headers: { "Content-Type": "image/jpeg" } })),
    http.get("/v1/cases/:caseId/pages/:n/words", () =>
      json({
        reading: "Weight loss of a stone",
        words: [
          { word_id: "p214-w1", text: "Seen", box: { x0: 0.1, y0: 0.1, x1: 0.2, y1: 0.12 } },
          { word_id: "p214-w3", text: "Weight", box: { x0: 0.1, y0: 0.3, x1: 0.2, y1: 0.32 } },
          { word_id: "p214-w4", text: "loss", box: { x0: 0.21, y0: 0.3, x1: 0.3, y1: 0.32 } },
        ],
      }),
    ),
    http.post("/v1/cases/:caseId/facts/:factId/verify", async ({ request }) => {
      sent.push(`verify ${JSON.stringify(await request.json())} if-match=${request.headers.get("if-match")}`);
      if (over.status) return HttpResponse.json({ error: { code: "invalid", message: "no", fields: [] } }, { status: over.status });
      const fact = { id: FACT_3, kind: "symptom", fields: {}, value: "Weight loss of a stone", word_ids: ["p214-w3", "p214-w4"], bbox: null, event_date: "2024-08-08", status: "verified", version: 4, flagged: false, needs_recheck: false, cites_correction: false, verified_by: null, verified_at: null, related: [], ...over.verified };
      return HttpResponse.json(fact as never, { headers: { etag: '"4"' } });
    }),
    http.put("/v1/cases/:caseId/questions/:q/opinion", async ({ request }) => {
      const body = (await request.json()) as { body: string; citation_refs: unknown[] };
      sent.push(`save ${JSON.stringify(body.citation_refs)}`);
      return ok(opinionOut({ body: body.body, citation_refs: body.citation_refs as never, version: 1 }), 1);
    }),
  );
}

const withFinding = (over = {}) => workspace("launch", { suggested: [suggestedFact()], ...over });
const openBox = async (user: ReturnType<typeof renderAt>["user"]) => {
  await user.click(await screen.findByRole("button", { name: /Weight loss of a stone/ }));
  return screen.findByRole("dialog", { name: "Check and cite" });
};

describe("with verify_at_cite on", () => {
  test("a finding not checked yet is listed apart from the checked facts, and opens the Check and cite box", async () => {
    flag(true);
    serve("launch", { workspace: withFinding() });
    reader([]);
    const { user } = renderAt(url);
    expect(await screen.findByRole("heading", { name: /Not checked yet/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Bleeding for 3 weeks/ })).toBeInTheDocument(); // the checked facts stay
    const box = await openBox(user);
    expect(within(box).getByText("Weight loss of a stone")).toBeInTheDocument();
    expect(within(box).getByText(/p\.214/)).toBeInTheDocument();
    // The words the finding cites, from the page's own words: not the word beside them.
    const cited = await within(box).findByLabelText("The words on the page");
    expect(cited).toHaveTextContent("Weight loss");
    expect(cited).not.toHaveTextContent("Seen");
    expect(await within(box).findByRole("img", { name: "Page 214" })).toBeInTheDocument();
    expect(within(box).getByRole("button", { name: CONFIRM })).toBeInTheDocument();
    expect(within(box).getByRole("button", { name: "Change the detail" })).toBeInTheDocument();
    expect(within(box).getByRole("button", { name: "Not right" })).toBeInTheDocument();
    expect(await axeViolations(box)).toEqual([]);
  });

  test("Yes, this is right checks the finding first and then cites it, with the server's checked value", async () => {
    flag(true);
    const { sent: puts } = serve("launch", { workspace: withFinding() });
    void puts;
    const order: string[] = [];
    reader(order);
    const { user } = renderAt(url);
    const box = await openBox(user);
    await user.click(within(box).getByRole("button", { name: CONFIRM }));
    const area = await screen.findByLabelText("Your opinion on this question");
    await waitFor(() => expect(seen((area as HTMLTextAreaElement).value)).toMatch(/\(page \d+\)/));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await user.tab(); // leaving the box saves
    await waitFor(() => expect(order).toHaveLength(2));
    expect(order[0]).toBe('verify {"action":"correct"} if-match="3"');
    expect(order[1]).toMatch(/^save .*"fact_id":"f3333333-3333-4333-8333-333333333333".*"quote_verbatim":"Weight loss of a stone".*"fact_version":4/);
    expect(screen.queryByRole("button", { name: /Weight loss of a stone/ })).not.toBeInTheDocument(); // now a checked fact in the opinion, not in the list
  });

  test("Change the detail checks the finding with the changed wording on the same words, then cites that", async () => {
    flag(true);
    serve("launch", { workspace: withFinding() });
    const order: string[] = [];
    reader(order, { verified: { value: "Weight loss of two stone", status: "edited" } });
    const { user } = renderAt(url);
    const box = await openBox(user);
    await user.click(within(box).getByRole("button", { name: "Change the detail" }));
    const field = within(box).getByLabelText("What the page says");
    expect(field).toHaveValue("Weight loss of a stone");
    await user.clear(field);
    await user.type(field, "Weight loss of two stone");
    await user.click(within(box).getByRole("button", { name: "Save and use it" }));
    await waitFor(() => expect(order[0]).toContain('"action":"edit"'));
    expect(order[0]).toContain('"new_value":"Weight loss of two stone"');
    expect(order[0]).toContain('"word_ids":["p214-w3","p214-w4"]');
    const area = await screen.findByLabelText("Your opinion on this question");
    await waitFor(() => expect(seen((area as HTMLTextAreaElement).value)).toMatch(/\(page \d+\)/));
  });

  test("Not right sets the finding aside and nothing is cited", async () => {
    flag(true);
    serve("launch", { workspace: withFinding() });
    const order: string[] = [];
    reader(order);
    const { user } = renderAt(url);
    const box = await openBox(user);
    await user.click(within(box).getByRole("button", { name: "Not right" }));
    await waitFor(() => expect(order[0]).toContain('"action":"not_right"'));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect((screen.getByLabelText("Your opinion on this question") as HTMLTextAreaElement).value).toBe("");
    expect(order).toHaveLength(1);
  });

  test("when the page does not show the changed wording, it says so plainly and nothing is cited", async () => {
    flag(true);
    serve("launch", { workspace: withFinding() });
    const order: string[] = [];
    reader(order, { status: 422 });
    const { user } = renderAt(url);
    const box = await openBox(user);
    await user.click(within(box).getByRole("button", { name: CONFIRM }));
    expect(await within(box).findByRole("alert")).toHaveTextContent("The words on the page do not show this");
    expect((screen.getByLabelText("Your opinion on this question") as HTMLTextAreaElement).value).toBe("");
  });

  test("someone who may not check a finding sees it and a plain message, and no button to confirm", async () => {
    flag(true);
    serve("launch", { workspace: withFinding({ can_check: false }) });
    reader([]);
    const { user } = renderAt(url);
    const box = await openBox(user);
    expect(within(box).getByText("Weight loss of a stone")).toBeInTheDocument();
    expect(within(box).getByText("Only the expert named on the case can check a finding.")).toBeInTheDocument();
    expect(within(box).queryByRole("button", { name: CONFIRM })).not.toBeInTheDocument();
    expect(within(box).queryByRole("button", { name: "Not right" })).not.toBeInTheDocument();
    expect(within(box).getByRole("button", { name: "Close" })).toBeInTheDocument();
  });
});

/** The workspace as the server answers it: the first time as given, every time after as `later`. Counts the asks. */
function workspaceThen(first: ReturnType<typeof workspace>, later: ReturnType<typeof workspace>) {
  const asked = { count: 0 };
  server.use(
    http.get("/v1/cases/:caseId/questions/:q/workspace", () => {
      asked.count += 1;
      return json(asked.count === 1 ? first : later);
    }),
  );
  return asked;
}

describe("after a check the workspace is read again", () => {
  const checkedNow = chip({ fact_id: FACT_3, page_id: PAGE_2, page_no: 214, value: "Weight loss of a stone", quote_verbatim: "Weight loss", fact_version: 4 });

  test("the checked finding is then among the checked facts, so a changed citation can be cited again", async () => {
    flag(true);
    serve("launch", {});
    const asked = workspaceThen(withFinding(), workspace("launch", { suggested: [], chips: [chip(), checkedNow] }));
    reader([]);
    const { user } = renderAt(url);
    const box = await openBox(user);
    await user.click(within(box).getByRole("button", { name: CONFIRM }));
    await waitFor(() => expect(asked.count).toBe(2));
    expect(await screen.findByRole("button", { name: /Weight loss of a stone/ })).toBeInTheDocument(); // a checked fact now
  });

  test("it is read again even when the save after the check fails", async () => {
    flag(true);
    serve("launch", {});
    const asked = workspaceThen(withFinding(), workspace("launch", { suggested: [], chips: [chip(), checkedNow] }));
    const order: string[] = [];
    reader(order);
    server.use(http.put("/v1/cases/:caseId/questions/:q/opinion", () => HttpResponse.json({ error: { code: "internal", message: "x", fields: [] } }, { status: 500 })));
    const { user } = renderAt(url);
    const box = await openBox(user);
    await user.click(within(box).getByRole("button", { name: CONFIRM }));
    await waitFor(() => expect(order[0]).toContain('"action":"correct"'));
    await waitFor(() => expect(asked.count).toBe(2));
    expect(await screen.findByRole("button", { name: /Weight loss of a stone/ })).toBeInTheDocument(); // checked, not lost from view
  });

  test("a finding that changed under the expert (412) is read again, and opening it again sends the new version", async () => {
    flag(true);
    serve("launch", {});
    const asked = workspaceThen(withFinding(), workspace("launch", { suggested: [suggestedFact({ fact_version: 5 })] }));
    const order: string[] = [];
    reader(order, { status: 412 });
    const { user } = renderAt(url);
    const box = await openBox(user);
    await user.click(within(box).getByRole("button", { name: CONFIRM }));
    expect(await within(box).findByRole("alert")).toHaveTextContent("changed since you opened it");
    await waitFor(() => expect(asked.count).toBe(2));
    await user.keyboard("{Escape}"); // the box says to close it and look again
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    const again = await openBox(user);
    await user.click(within(again).getByRole("button", { name: CONFIRM }));
    await waitFor(() => expect(order).toHaveLength(2));
    expect(order[0]).toContain('if-match="3"');
    expect(order[1]).toContain('if-match="5"');
  });
});

describe("with verify_at_cite off", () => {
  test("the picker is as it was: checked facts only, and no list of unchecked findings", async () => {
    flag(false);
    serve("launch", { workspace: withFinding() });
    renderAt(url);
    expect(await screen.findByRole("button", { name: /Bleeding for 3 weeks/ })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: /Not checked yet/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Weight loss of a stone/ })).not.toBeInTheDocument();
  });

  test("if the flags cannot be read the picker is as it was", async () => {
    server.use(http.get("/v1/feature-flags", () => HttpResponse.json({ error: { code: "internal", message: "x", fields: [] } }, { status: 500 })));
    serve("launch", { workspace: withFinding() });
    renderAt(url);
    expect(await screen.findByRole("button", { name: /Bleeding for 3 weeks/ })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: /Not checked yet/ })).not.toBeInTheDocument();
  });
});

void PAGE_2;
