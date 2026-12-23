// U-062: "Add the page" adds the page. A page number typed by hand is said to be only words; with one checked
// fact on that page it becomes that fact's citation, and with no page typed the expert is told what to click.
import { screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test } from "vitest";
import { http, server } from "../../test/api";
import { CASE_A } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { FACT_2, lintIssue, ok, opinionOut, Q1, seen, serve, workspace } from "./testing";
import { WRITE_MESSAGES as M } from "./words";

async function open(body: string, words: string, sentence: [number, number] = [0, body.length]) {
  const issue = lintIssue({ words, sentence_start: sentence[0], sentence_end: sentence[1] });
  serve("launch", { workspace: workspace("launch", { opinion: opinionOut({ body, lint: [issue] }) }) });
  const sent: { body: string; citation_refs: { fact_id: string }[] }[] = [];
  server.use(
    http.put("/v1/cases/:caseId/questions/:q/opinion", async ({ request }) => {
      const out = (await request.json()) as (typeof sent)[number];
      sent.push(out);
      return ok(opinionOut({ body: out.body, citation_refs: out.citation_refs as never, lint: [issue], version: 1 + sent.length }), 1 + sent.length);
    }),
  );
  const { user } = renderAt(`/cases/${CASE_A}/opinion?q=${Q1}`);
  const box = (await screen.findByLabelText(M["write.opinion.editor"]!)) as HTMLTextAreaElement;
  const checks = screen.getByRole("region", { name: M["write.opinion.checks"] });
  return { sent, user, box, checks, add: within(checks).getByRole("button", { name: M["write.opinion.add_page"]! }) };
}

test("a typed (page 214) with one fact on that page becomes that fact's citation", async () => {
  const { sent, user, box, checks, add } = await open("Noted (page 214).", "page 214");
  expect(within(checks).getByText(/A page number you type is only words\./)).toBeInTheDocument();
  await user.click(add);
  expect(seen(box.value)).toBe("Noted (page 214).");
  expect(screen.getByText(/Added \(page 214\) for: Iron deficiency on file/)).toBeInTheDocument();
  await user.click(box);
  await user.tab();
  await waitFor(() => expect(sent.at(-1)).toMatchObject({ body: "Noted [[cite:1]].", citation_refs: [{ fact_id: FACT_2 }] }));
});

test("a page typed without brackets stays, and the citation goes at the end of its sentence", async () => {
  const { sent, user, box, add } = await open("Seen on page 214.", "page 214");
  await user.click(add);
  expect(seen(box.value)).toBe("Seen on page 214 (page 214).");
  await user.click(box);
  await user.tab();
  await waitFor(() => expect(sent.at(-1)).toMatchObject({ body: "Seen on page 214 [[cite:1]].", citation_refs: [{ fact_id: FACT_2 }] }));
});

test("with no page typed it says what to click, and that click adds the page to the sentence", async () => {
  const body = "Review was due in 3 weeks. Then it ended.";
  const { user, box, add } = await open(body, "3 weeks", [0, 26]);
  await user.click(add);
  expect(screen.getByText(M["write.opinion.choose_fact"]!)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: /Bleeding for 3 weeks/ }));
  expect(seen(box.value)).toBe("Review was due in 3 weeks (page 118). Then it ended.");
  expect(screen.queryByText(M["write.opinion.choose_fact"]!)).not.toBeInTheDocument();
});

// R3-01: the warning's place is in the saved words; what is typed since must not move the page number.
async function openUnsaved(body: string, words: string, sentence: [number, number]) {
  const view = await open(body, words, sentence);
  // The save is held until the test ends, so the warnings stay those of the saved words.
  const held = new Promise<void>((resolve) => (release = resolve));
  server.use(
    http.put("/v1/cases/:caseId/questions/:q/opinion", async () => {
      await held;
      return ok(opinionOut({ body, version: 2 }), 2);
    }),
  );
  return view;
}

let release = () => {};
afterEach(() => release());

const TWO = "First. Review was due in 3 weeks. Then it ended.";

test("words typed earlier in the box do not move where the clicked fact's page goes", async () => {
  const { user, box, add } = await openUnsaved(TWO, "3 weeks", [7, 33]);
  await user.type(box, "Ten more words are here. ", { initialSelectionStart: 0, initialSelectionEnd: 0 });
  await user.click(add);
  await user.click(screen.getByRole("button", { name: /Bleeding for 3 weeks/ }));
  expect(seen(box.value)).toBe("Ten more words are here. First. Review was due in 3 weeks (page 118). Then it ended.");
});

test("words typed earlier do not move the page when the one fact on a typed page is added", async () => {
  const { user, box, add } = await openUnsaved("First. Seen on page 214. Then.", "page 214", [7, 24]);
  await user.type(box, "Ten more words are here. ", { initialSelectionStart: 0, initialSelectionEnd: 0 });
  await user.click(add);
  expect(seen(box.value)).toBe("Ten more words are here. First. Seen on page 214 (page 214). Then.");
});

test("if the sentence itself has changed it says to press again, and nothing is placed by the old position", async () => {
  const { user, box, add } = await openUnsaved(TWO, "3 weeks", [7, 33]);
  await user.type(box, " really", { initialSelectionStart: 17, initialSelectionEnd: 17 });
  await user.click(add);
  expect(screen.getByText(M["write.opinion.sentence_changed"]!)).toBeInTheDocument();
  expect(screen.queryByText(M["write.opinion.choose_fact"]!)).not.toBeInTheDocument();
});
