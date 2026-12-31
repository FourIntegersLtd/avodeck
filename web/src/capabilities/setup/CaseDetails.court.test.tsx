// N-039: the court's number for the case, under the pack's own word, optional.
import { screen, waitFor } from "@testing-library/react";
import { expect, test } from "vitest";
import { http, HttpResponse, json, server } from "../../test/api";
import { CASE_A } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { caseItem, inCase, jurisdiction, type PackRun } from "./testing";

function open(run: PackRun, word: string, saved: string | null) {
  inCase(run);
  const sent: Record<string, unknown>[] = [];
  const place = jurisdiction(run);
  const item = { ...caseItem(run), court_number: saved };
  server.use(
    http.get("/v1/cases/:caseId", () => HttpResponse.json(item, { headers: { etag: '"3"' } })),
    http.get("/v1/jurisdictions/:code", () => json({ ...place, vocabulary: { ...place.vocabulary, court_number: word } })),
    http.get("/v1/cases/:caseId/instructions", () => json([])),
    http.get("/v1/cases/:caseId/parties", () => json([])),
    http.get("/v1/cases/:caseId/instructing-parties", () =>
      json({
        current: [{ id: "i1", type_key: "x", name: "A Person", firm: "A Firm", email: null, reference: null, effective_from: "2026-01-01", effective_to: null, replaces_id: null, version: 1 }],
        history: [],
        joint: false,
      }),
    ),
    http.get("/v1/cases/:caseId/prefill", () => json({ reading: false, rejected: 0, suggestions: [] })),
    http.patch("/v1/cases/:caseId", async ({ request }) => {
      sent.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json(item, { headers: { etag: '"4"' } });
    }),
  );
  return { ...renderAt(`/cases/${CASE_A}/details`), sent };
}

const save = (user: ReturnType<typeof renderAt>["user"]) => user.click(screen.getByRole("button", { name: "Save case details" }));

test.each([
  ["launch", "Court or claim number"],
  ["fixture", "Zz docket number"],
] as const)("the court number box carries the pack's word and is saved trimmed (%s)", async (run, word) => {
  const { user, sent } = open(run, word, null);
  const box = await screen.findByLabelText(`${word} (optional)`);
  await user.type(box, "  AB12C345 ");
  await save(user);
  await waitFor(() => expect(sent[0]).toMatchObject({ court_number: "AB12C345" }));
});

test("a saved court number is shown, and clearing it saves none", async () => {
  const { user, sent } = open("launch", "Court or claim number", "K0001");
  const box = await screen.findByLabelText("Court or claim number (optional)");
  expect(box).toHaveValue("K0001");
  await user.clear(box);
  await save(user);
  await waitFor(() => expect(sent[0]).toMatchObject({ court_number: null }));
});
