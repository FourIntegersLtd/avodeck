// N-015: the expert sees "(page 118)" where a fact is cited, never the stored marker; the link to the fact is kept.
import { screen, waitFor } from "@testing-library/react";
import { expect, test } from "vitest";
import { http, json, server } from "../../test/api";
import { CASE_A } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { chip, FACT_1, ok, opinionOut, PAGE_1, Q1, serve, workspace } from "./testing";
import { WRITE_MESSAGES as M } from "./words";

const url = `/cases/${CASE_A}/opinion?q=${Q1}`;
const ref = { fact_id: FACT_1, page_id: PAGE_1, quote_verbatim: "bleeding for three weeks", fact_version: 2 };
/** What is on the screen: characters nobody can see are left out. */
const seen = (text: string) => text.replace(/[\u2060-\u2064]/g, "");

function saves() {
  const sent: { body: string; citation_refs: unknown[] }[] = [];
  server.use(
    http.put("/v1/cases/:caseId/questions/:q/opinion", async ({ request }) => {
      const body = (await request.json()) as (typeof sent)[number];
      sent.push(body);
      return ok(opinionOut({ body: body.body, citation_refs: [ref], version: sent.length }), sent.length);
    }),
  );
  return sent;
}

async function open(body?: string) {
  serve("launch", body === undefined ? {} : { workspace: workspace("launch", { opinion: opinionOut({ body, citation_refs: [ref] }) }) });
  const sent = saves();
  const { user } = renderAt(url);
  const box = (await screen.findByLabelText(M["write.opinion.editor"]!)) as HTMLTextAreaElement;
  return { sent, user, box };
}

test("clicking a fact shows its page in the box and saves the link to the fact", async () => {
  const { sent, user, box } = await open();
  await user.type(box, "Seen ");
  await user.click(screen.getByRole("button", { name: /Bleeding for 3 weeks/ }));
  expect(seen(box.value)).toBe("Seen (page 118)");
  await user.tab();
  await waitFor(() => expect(sent.at(-1)).toMatchObject({ body: "Seen [[cite:1]]", citation_refs: [{ fact_id: FACT_1, quote_verbatim: chip().quote_verbatim }] }));
});

test("a saved opinion opens with pages, and typing around them keeps the link", async () => {
  const { sent, user, box } = await open("It began early [[cite:1]].");
  expect(seen(box.value)).toBe("It began early (page 118).");
  await user.type(box, " Then more.");
  await user.tab();
  await waitFor(() => expect(sent.at(-1)).toMatchObject({ body: "It began early [[cite:1]]. Then more.", citation_refs: [ref] }));
});

test("page numbers the expert types by hand are only words, never a citation", async () => {
  const { sent, user, box } = await open("A [[cite:1]].");
  await user.type(box, " Also (page 118).");
  await user.tab();
  await waitFor(() => expect(sent.at(-1)?.body).toBe("A [[cite:1]]. Also (page 118)."));
});

test("deleting into a citation takes the whole of it out, with the caret where it was", async () => {
  const { sent, user, box } = await open("Start [[cite:1]] end");
  await user.click(box);
  const after = box.value.indexOf(")") + 1;
  box.setSelectionRange(after, after);
  await user.keyboard("{Backspace}");
  await waitFor(() => expect(box.value).toBe("Start  end"));
  expect(box.selectionStart).toBe("Start ".length);
  await user.tab();
  await waitFor(() => expect(sent.at(-1)).toMatchObject({ body: "Start  end", citation_refs: [] }));
});

test("earlier versions show pages, not markers", async () => {
  const opinion = opinionOut({ body: "Now [[cite:1]].", citation_refs: [ref], version: 2 });
  serve("launch", { workspace: workspace("launch", { opinion }) });
  server.use(
    http.get("/v1/cases/:caseId/opinions/:id/versions", () =>
      json({ versions: [{ version_no: 1, body: "Before [[cite:1]].", citation_refs: [ref], clip_refs: [], view: null, provisional: false, test_text: null, restored_from: null, saved_by: null, saved_at: "2026-10-18T09:00:00Z" }] }),
    ),
  );
  const { user } = renderAt(url);
  await user.click(await screen.findByRole("button", { name: M["write.opinion.versions"]! }));
  expect(await screen.findByText("Before (page 118).")).toBeInTheDocument();
});

test("a citation of a fact no longer in the lists still shows its page, not a fact number", async () => {
  const gone = { fact_id: "f9999999-9999-4999-8999-999999999999", page_id: "99999999-9999-4999-8999-999999999999", quote_verbatim: "no longer listed", fact_version: 1 };
  const opinion = { ...opinionOut({ body: "Old view [[cite:1]].", citation_refs: [gone] }), cited_pages: { [gone.page_id]: 77 } };
  serve("launch", { workspace: workspace("launch", { opinion }) });
  renderAt(url);
  const box = (await screen.findByLabelText(M["write.opinion.editor"]!)) as HTMLTextAreaElement;
  expect(seen(box.value)).toBe("Old view (page 77).");
});
