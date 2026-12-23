// R2-08: words copied from another question's opinion never attach to a different fact. The pasted "(page 118)"
// cites the fact it was copied from where this question has it, and is only words where it has not.
import { screen, waitFor } from "@testing-library/react";
import { expect, test } from "vitest";
import { http, json, server } from "../../test/api";
import { CASE_A } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { chip, FACT_1, FACT_3, ok, opinionOut, PAGE_1, PAGE_2, Q1, Q2, seen, serve, workspace } from "./testing";
import { WRITE_MESSAGES as M } from "./words";

const own = { fact_id: FACT_1, page_id: PAGE_1, quote_verbatim: "bleeding for three weeks", fact_version: 2 };
// Another fact, on another copy of a page with the same number: the two read "(page 118)" alike.
const other = chip({ fact_id: FACT_3, page_id: PAGE_2, value: "Weight loss of a stone", quote_verbatim: "lost a stone" });
const theirs = { fact_id: FACT_3, page_id: PAGE_2, quote_verbatim: "lost a stone", fact_version: 2 };

async function copyFromSecondQuestion(firstHasTheFact: boolean) {
  serve("launch");
  const sent: { body: string; citation_refs: unknown[] }[] = [];
  server.use(
    http.get("/v1/cases/:caseId/questions/:q/workspace", ({ params }) =>
      json(
        params.q === Q2
          ? workspace("launch", { question_id: Q2, chips: [other], opinion: opinionOut({ question_id: Q2, body: "Seen [[cite:1]].", citation_refs: [theirs] }) })
          : workspace("launch", { chips: firstHasTheFact ? [chip(), other] : [chip()], opinion: opinionOut({ body: "Mine [[cite:1]].", citation_refs: [own] }) }),
      ),
    ),
    http.put("/v1/cases/:caseId/questions/:q/opinion", async ({ request }) => {
      const body = (await request.json()) as (typeof sent)[number];
      sent.push(body);
      return ok(opinionOut({ body: body.body, citation_refs: body.citation_refs as never, version: 1 + sent.length }), 1 + sent.length);
    }),
  );
  const second = renderAt(`/cases/${CASE_A}/opinion?q=${Q2}`);
  const copied = ((await screen.findByLabelText(M["write.opinion.editor"]!)) as HTMLTextAreaElement).value;
  expect(seen(copied)).toBe("Seen (page 118).");
  second.unmount();

  const { user } = renderAt(`/cases/${CASE_A}/opinion?q=${Q1}`);
  const box = (await screen.findByLabelText(M["write.opinion.editor"]!)) as HTMLTextAreaElement;
  await user.click(box);
  box.setSelectionRange(box.value.length, box.value.length);
  await user.paste(` ${copied}`);
  expect(seen(box.value)).toBe("Mine (page 118). Seen (page 118).");
  await user.tab();
  await waitFor(() => expect(sent.length).toBeGreaterThan(0));
  return sent;
}

test("a citation pasted from another question never attaches to this question's fact of the same number and page", async () => {
  const sent = await copyFromSecondQuestion(false);
  expect(sent.at(-1)).toMatchObject({ body: "Mine [[cite:1]]. Seen (page 118).", citation_refs: [own] });
});

test("a citation pasted into a question that has its fact still cites that fact", async () => {
  const sent = await copyFromSecondQuestion(true);
  expect(sent.at(-1)).toMatchObject({ body: "Mine [[cite:1]]. Seen [[cite:2]].", citation_refs: [own, theirs] });
});
