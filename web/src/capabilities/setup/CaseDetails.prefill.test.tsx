// N-018: what the letter says lands in the right boxes: the firm as the firm and the other side.
// R4-11: who it is about is never read from the letter; the expert writes it, and the letter is read once it is saved.
import { bornValues, typeBorn } from "./Born.testing";
import { screen, waitFor, within } from "@testing-library/react";
import { expect, test } from "vitest";
import { http, HttpResponse, json, server } from "../../test/api";
import { CASE_A } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { caseItem, inCase, questions } from "./testing";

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

const LETTER = [
  { field: "instructing_party_name", value: "R. Tennant" },
  { field: "instructing_party_firm", value: "Harland & Price LLP" },
  { field: "other_side_name", value: "Brookvale Surgery" },
  { field: "other_side_name", value: "Dr R Patel" },
];

test("the firm and the other side are filled in their own boxes, and saved; who it is about is the expert's to write", async () => {
  const { user, sent } = open(LETTER);
  const region = await who();
  await waitFor(() => expect(within(region).getByLabelText("Firm or organisation")).toHaveValue("Harland & Price LLP"));
  expect(within(region).getByLabelText("Name of the person who instructed you")).toHaveValue("R. Tennant");
  const boxes = within(otherSide()).getAllByRole("textbox");
  expect(boxes.map((b) => (b as HTMLInputElement).value)).toEqual(["Brookvale Surgery", "Dr R Patel"]);
  expect(nameBox()).toHaveValue("");
  expect(bornValues()).toEqual(["", "", ""]);
  await user.type(nameBox(), "Jane Sample");
  await typeBorn(user, "04", "03", "1961");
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

test("someone already on the other side is not filled again", async () => {
  open(LETTER, { identityRecorded: true, parties: [{ name: "Brookvale Surgery" }] });
  await waitFor(() => expect(within(otherSide()).getByRole("textbox")).toHaveValue("Dr R Patel"));
});

const AFTER_NAME = "We'll read the letter once the name of the person it is about is saved.";

test("a letter waiting for the name says so, until the name is saved (R4-11)", async () => {
  const { user } = open([]);
  server.use(
    http.get("/v1/cases/:caseId/instructions", () => json([{ id: IV, kind: "letter", version_no: 1 }])),
  );
  const letter = await screen.findByRole("region", { name: "Letter of instruction" });
  expect(await within(letter).findByText(AFTER_NAME)).toBeInTheDocument();
  await user.type(nameBox(), "Jane Sample");
  await save(user);
  await waitFor(() => expect(within(letter).queryByText(AFTER_NAME)).toBeNull());
});

test("the questions screen says the letter waits for the name, not that it is being read (R4-11)", async () => {
  inCase("launch");
  server.use(
    http.get("/v1/cases/:caseId/questions", () =>
      json(questions({ questions: [], assumptions: [], unread: true, reading: false, warnings: ["setup.questions.warning.needs_name"] })),
    ),
  );
  renderAt(`/cases/${CASE_A}/questions`);
  expect(await screen.findByText(AFTER_NAME)).toBeInTheDocument();
  expect(screen.queryByText("setup.questions.warning.needs_name")).toBeNull();
  expect(screen.queryByText("We couldn't read the letter. Please try again.")).toBeNull();
});

test("a firm from the letter with no person's name does not hold up the save, and stays suggested (R4-12)", async () => {
  const { user, sent } = open(
    [
      { field: "instructing_party_firm", value: "Harland & Price LLP" },
      { field: "due_date", value: "2027-06-01" },
    ],
    { identityRecorded: true },
  );
  const region = await who();
  await waitFor(() => expect(within(region).getByLabelText("Firm or organisation")).toHaveValue("Harland & Price LLP"));
  await save(user);
  await waitFor(() => expect(sent.decision).toEqual([{ id: "s1", decision: "accepted" }]));
  expect(sent.instructing).toBeUndefined();
  expect(within(region).getByLabelText("Firm or organisation")).toHaveValue("Harland & Price LLP");
});

test("a refused part leaves only what was saved settled, and a retry settles the rest (R4-12)", async () => {
  const { user, sent } = open(LETTER, { identityRecorded: true });
  let refuse = true;
  server.use(
    http.post("/v1/cases/:caseId/parties", async () =>
      refuse ? json({ error: { code: "invalid", fields: {} } }, 422) : json({}, 201),
    ),
  );
  const region = await who();
  await waitFor(() => expect(within(region).getByLabelText("Firm or organisation")).toHaveValue("Harland & Price LLP"));
  const settled = () => (sent.decision as { id: string }[] | undefined)?.map((d) => d.id) ?? [];
  await save(user);
  await waitFor(() => expect(settled()).toEqual(["s0", "s1"]));
  refuse = false;
  await save(user);
  await waitFor(() => expect(settled()).toEqual(["s0", "s1", "s2", "s3"]));
});
