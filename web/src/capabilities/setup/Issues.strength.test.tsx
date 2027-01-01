// A word the expert typed counts for less on its own than a word the pack offers, and the screen says so.
import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { http, json, server } from "../../test/api";
import { CASE_A } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { flagsOn, focus, focusIssue, focusTerm, inCase, type PackRun } from "./testing";
import { sw } from "./words";

const TERMS = [
  focusTerm({ id: "e1111111-1111-4111-8111-111111111111", term: "zzpackstrong", strength: "strong" }),
  focusTerm({ id: "e2222222-2222-4222-8222-222222222222", term: "zzpackweak", strength: "weak" }),
  focusTerm({ id: "e3333333-3333-4333-8333-333333333333", term: "zzmine", origin: "expert", topic_key: null, strength: "weak" }),
];

describe.each<PackRun>(["launch", "fixture"])("under the %s packs", (run) => {
  test("only the expert's own weak word says it counts for less", async () => {
    inCase(run);
    flagsOn("focus_filter");
    const body = focus({ issues: [focusIssue({ terms: TERMS })] });
    server.use(http.get("/v1/cases/:caseId/focus", () => json(body)));
    renderAt(`/cases/${CASE_A}/issues`);
    const card = await screen.findByRole("article", { name: "Issue 1" });
    const note = sw("issues.word_counts_less");
    expect(note).not.toBe("issues.word_counts_less");
    expect(within(card).getAllByText(note)).toHaveLength(1);
    expect(within(card).getByRole("checkbox", { name: "zzmine" })).toHaveAccessibleDescription(note);
    for (const name of ["zzpackstrong", "zzpackweak"]) {
      expect(within(card).getByRole("checkbox", { name })).not.toHaveAccessibleDescription(note);
    }
  });

  // A word two topics share is two rows on the server and one word to the expert: one box, one tick, counted once.
  test("a word two topics share is one checkbox, and a tick or untick reaches every row", async () => {
    inCase(run);
    flagsOn("focus_filter");
    let terms = [
      focusTerm({ id: "e1111111-1111-4111-8111-111111111111", term: "zzshared", topic_key: "t1", strength: "strong", ticked: false }),
      focusTerm({ id: "e2222222-2222-4222-8222-222222222222", term: "ZZshared", topic_key: "t2", strength: "weak", ticked: false }),
      focusTerm({ id: "e3333333-3333-4333-8333-333333333333", term: "zzother", ticked: false }),
    ];
    server.use(
      http.get("/v1/cases/:caseId/focus", () => json(focus({ issues: [focusIssue({ terms })] }))),
      http.patch("/v1/cases/:caseId/focus/terms/:id", async ({ request, params }) => {
        const { ticked } = (await request.json()) as { ticked: boolean };
        const next = { ...terms.find((x) => x.id === params.id)!, ticked };
        next.version += 1;
        terms = terms.map((x) => (x.id === next.id ? next : x));
        return json(next);
      }),
    );
    const { user } = renderAt(`/cases/${CASE_A}/issues`);
    const card = await screen.findByRole("article", { name: "Issue 1" });
    expect(within(card).getAllByRole("checkbox")).toHaveLength(2);
    const box = within(card).getByRole("checkbox", { name: "zzshared" });
    await user.click(box);
    await waitFor(() => expect(terms.map((x) => x.ticked)).toEqual([true, true, false]));
    expect(screen.getByText("1 issue · 1 word ticked")).toBeInTheDocument();
    await user.click(box);
    await waitFor(() => expect(terms.map((x) => x.ticked)).toEqual([false, false, false]));
    expect(box).not.toBeChecked();
  });
});
