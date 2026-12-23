// N-018: what the letter says lands in the right boxes: the firm as the firm, the other side, and who it is about.
import { screen, waitFor, within } from "@testing-library/react";
import { expect, test } from "vitest";
import { http, HttpResponse, json, server } from "../../test/api";
import { CASE_A } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { caseItem, inCase } from "./testing";

const IV = "b1111111-1111-4111-8111-111111111111";

function open(suggestions: { field: string; value: string }[], opts: { identityRecorded?: boolean; parties?: { name: string }[] } = {}) {
  inCase("launch");
  const sent: Record<string, unknown[]> = {};
  const record = (key: string, body: unknown) => (sent[key] ??= []).push(body);
  server.use(
    http.get("/v1/cases/:caseId", () => HttpResponse.json(caseItem("launch"), { headers: { etag: '"3"' } })),
    http.get("/v1/cases/:caseId/instructions", () => json([])),
    http.get("/v1/cases/:caseId/parties", () =>
      json((opts.parties ?? []).map((p, i) => ({ ...p, id: `p${i}`, role_key: "other_side" }))),
    ),
    http.get("/v1/cases/:caseId/instructing-parties", () => json({ current: [], history: [], joint: false })),
    http.get("/v1/cases/:caseId/subject", () =>
      json({ identity_recorded: Boolean(opts.identityRecorded), date_of_birth_recorded: Boolean(opts.identityRecorded) }),
    ),
    http.get("/v1/cases/:caseId/prefill", () =>
      json({
        reading: false,
        rejected: 0,
        suggestions: suggestions.map((s, i) => ({ ...s, id: `s${i}`, status: "suggested", word_ids: ["p1-w4"], decided_at: null, instruction_version_id: IV })),
      }),
    ),
    http.patch("/v1/cases/:caseId/prefill/:id", async ({ request, params }) => {
      record("decision", { id: params.id, ...((await request.json()) as object) });
      return json({});
    }),
    http.patch("/v1/cases/:caseId", () => HttpResponse.json(caseItem("launch"), { headers: { etag: '"4"' } })),
    http.post("/v1/cases/:caseId/instructing-parties", async ({ request }) => {
      record("instructing", await request.json());
      return json({}, 201);
    }),
    http.post("/v1/cases/:caseId/parties", async ({ request }) => {
      record("party", await request.json());
      return json({}, 201);
    }),
    http.put("/v1/cases/:caseId/subject/identity", async ({ request }) => {
      record("identity", await request.json());
      return json({});
    }),
  );
  return { ...renderAt(`/cases/${CASE_A}/details`), sent };
}

const who = () => screen.findByRole("region", { name: "Who instructed you?" });
const otherSide = () => screen.getByRole("region", { name: "The other side" });
const save = (user: ReturnType<typeof renderAt>["user"]) => user.click(screen.getByRole("button", { name: "Save case details" }));
const nameBox = () => document.querySelector<HTMLInputElement>('input[name="subject_name"]')!;
const bornBox = () => document.querySelector<HTMLInputElement>('input[name="subject_date_of_birth"]')!;

const LETTER = [
  { field: "instructing_party_name", value: "R. Tennant" },
  { field: "instructing_party_firm", value: "Harland & Price LLP" },
  { field: "other_side_name", value: "Brookvale Surgery" },
  { field: "other_side_name", value: "Dr R Patel" },
  { field: "subject_name", value: "Jane Sample" },
  { field: "subject_date_of_birth", value: "1961-03-04" },
];

test("the firm, the other side and who it is about are filled in their own boxes, and saved", async () => {
  const { user, sent } = open(LETTER);
  const region = await who();
  await waitFor(() => expect(within(region).getByLabelText("Firm or organisation")).toHaveValue("Harland & Price LLP"));
  expect(within(region).getByLabelText("Their name")).toHaveValue("R. Tennant");
  const boxes = within(otherSide()).getAllByRole("textbox");
  expect(boxes.map((b) => (b as HTMLInputElement).value)).toEqual(["Brookvale Surgery", "Dr R Patel"]);
  expect(nameBox()).toHaveValue("Jane Sample");
  expect(bornBox()).toHaveValue("04/03/1961");
  await save(user);
  await waitFor(() => expect(sent.identity).toEqual([{ name: "Jane Sample", other_names: [], date_of_birth: "04/03/1961" }]));
  expect(sent.party).toEqual([
    { role_key: "other_side", name: "Brookvale Surgery" },
    { role_key: "other_side", name: "Dr R Patel" },
  ]);
  expect(sent.instructing![0]).toMatchObject({ name: "R. Tennant", firm: "Harland & Price LLP" });
  await waitFor(() => expect(sent.decision).toHaveLength(LETTER.length));
  expect((sent.decision as { decision: string }[]).map((d) => d.decision)).toEqual(LETTER.map(() => "accepted"));
});

test("someone already on the other side, and details already recorded, are not filled again", async () => {
  open(LETTER, { identityRecorded: true, parties: [{ name: "Brookvale Surgery" }] });
  await waitFor(() => expect(within(otherSide()).getByRole("textbox")).toHaveValue("Dr R Patel"));
  expect(nameBox()).toHaveValue("");
  expect(bornBox()).toHaveValue("");
});

test("a date of birth from the letter with no name does not stop the case details saving", async () => {
  const { user, sent } = open([{ field: "subject_date_of_birth", value: "1961-03-04" }]);
  await waitFor(() => expect(bornBox()).toHaveValue("04/03/1961"));
  await save(user);
  expect(await screen.findByText("Saved")).toBeInTheDocument();
  expect(sent.identity).toBeUndefined();
  expect(sent.decision).toBeUndefined();
});
