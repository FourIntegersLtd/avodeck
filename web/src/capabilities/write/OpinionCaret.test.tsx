// S15 Your opinion: when words the expert deletes take a citation out of the text, the citations after it are
// renumbered (`prune`); the caret must stay where the expert was working, not jump to the end of the box.
import { screen, waitFor } from "@testing-library/react";
import { expect, test } from "vitest";
import { CASE_A } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { FACT_1, FACT_2, opinionOut, PAGE_1, PAGE_2, Q1, serve, workspace } from "./testing";
import { WRITE_MESSAGES as M } from "./words";

const url = `/cases/${CASE_A}/opinion?q=${Q1}`;
const refs = [
  { fact_id: FACT_1, page_id: PAGE_1, quote_verbatim: "bleeding for three weeks", fact_version: 2 },
  { fact_id: FACT_2, page_id: PAGE_2, quote_verbatim: "iron deficiency anaemia", fact_version: 1 },
];

async function open(body: string) {
  serve("launch", { workspace: workspace("launch", { opinion: opinionOut({ body, citation_refs: refs, lint: [] }) }) });
  const { user } = renderAt(url);
  const box = (await screen.findByLabelText(M["write.opinion.editor"]!)) as HTMLTextAreaElement;
  await user.click(box);
  return { user, box };
}

test("deleting a citation marker renumbers the later ones and the caret stays where the words were deleted", async () => {
  const { user, box } = await open("A [[cite:1]] B [[cite:2]].");
  box.setSelectionRange(2, "A [[cite:1]]".length);
  await user.keyboard("{Delete}");
  await waitFor(() => expect(box.value).toBe("A  B [[cite:1]]."));
  expect([box.selectionStart, box.selectionEnd]).toEqual([2, 2]);
});

test("breaking a marker by typing renumbers the later ones and the caret stays at the edit", async () => {
  const { user, box } = await open("A [[cite:1]] B [[cite:2]].");
  box.setSelectionRange("A [[cite:1]]".length, "A [[cite:1]]".length);
  await user.keyboard("{Backspace}{Backspace}"); // takes the end of the first marker: "A [[cite:1"
  await waitFor(() => expect(box.value).toBe("A [[cite:1 B [[cite:1]]."));
  expect(box.selectionStart).toBe("A [[cite:1".length);
});
