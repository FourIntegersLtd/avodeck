// S04 after the 23 Dec 2026 re-audit (N-038, N-019): the person the report goes to shows their email, can be
// changed and removed, and an address the server refuses is said beside its box, never "Saved".
import { screen, waitFor, within } from "@testing-library/react";
import { expect, test } from "vitest";
import { apiError, http, HttpResponse, json, server } from "../../test/api";
import { CASE_A } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { caseItem, inCase } from "./testing";

const IP = "e1111111-1111-4111-8111-111111111111";
const BAD = "That email address doesn't look right. Check it, or leave the box empty.";

const person = (over: Record<string, unknown> = {}) => ({
  id: IP,
  type_key: "lawyer",
  name: "R. Tennant",
  firm: "Harland & Price LLP",
  email: "rt@example.test",
  reference: null,
  effective_from: "2026-12-01",
  effective_to: null,
  replaces_id: null,
  version: 4,
  ...over,
});

function open(people = [person()]) {
  inCase("launch");
  let current = people;
  const sent: { method: string; body?: unknown; match?: string | null }[] = [];
  server.use(
    http.get("/v1/cases/:caseId", () => HttpResponse.json(caseItem("launch"), { headers: { etag: '"3"' } })),
    http.get("/v1/cases/:caseId/instructions", () => json([])),
    http.get("/v1/cases/:caseId/parties", () => json([])),
    http.get("/v1/cases/:caseId/prefill", () => json({ reading: false, rejected: 0, suggestions: [] })),
    http.get("/v1/cases/:caseId/instructing-parties", () => json({ current, history: [], joint: current.length > 1 })),
    http.patch("/v1/cases/:caseId/instructing-parties/:id", async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      sent.push({ method: "PATCH", body, match: request.headers.get("if-match") });
      current = current.map((p) => ({ ...p, ...body, version: p.version + 1 }));
      return json(current[0]!);
    }),
    http.delete("/v1/cases/:caseId/instructing-parties/:id", () => {
      sent.push({ method: "DELETE" });
      current = [];
      return new HttpResponse(null, { status: 204 });
    }),
  );
  return { ...renderAt(`/cases/${CASE_A}/details`), sent };
}

const who = () => screen.findByRole("region", { name: "Who instructed you?" });
const save = (user: ReturnType<typeof renderAt>["user"]) => user.click(screen.getByRole("button", { name: "Save case details" }));
const emailBox = async () => within(await who()).findByLabelText("Their email address (optional)");

test("an address the server refuses is said beside the box, and the page does not say Saved", async () => {
  const { user } = open([]);
  server.use(http.post("/v1/cases/:caseId/instructing-parties", () => apiError(422, "invalid", { fields: ["body.email"] })));
  const box = await emailBox();
  await user.type(within(await who()).getByLabelText("Name of the person who instructed you"), "Ms Rees");
  await user.type(within(await who()).getByLabelText("Firm or organisation"), "Rees & Co");
  await user.type(box, "abc");
  await save(user);
  await waitFor(() => expect(box).toHaveAttribute("aria-invalid", "true"));
  expect(box).toHaveAccessibleDescription(BAD);
  expect(box).toHaveValue("abc");
  expect(screen.queryByText("Saved")).toBeNull();
});

test("a saved person shows their email address, or says there is none", async () => {
  open([person(), person({ id: "e2222222-1111-4111-8111-111111111111", name: "B Lee", firm: "Lee Ltd", email: null })]);
  const region = await who();
  expect(await within(region).findByText("R. Tennant, Harland & Price LLP")).toBeInTheDocument();
  expect(within(region).getByText("rt@example.test")).toBeInTheDocument();
  expect(within(region).getByText("No email address")).toBeInTheDocument();
});

test("a saved person is changed and saved with the one save button", async () => {
  const { user, sent } = open();
  await user.click(await within(await who()).findByRole("button", { name: "Change R. Tennant" }));
  const box = await emailBox();
  expect(box).toHaveValue("rt@example.test");
  expect(within(await who()).getByLabelText("Name of the person who instructed you")).toHaveValue("R. Tennant");
  await user.clear(box);
  await user.type(box, "new@example.test");
  await save(user);
  await waitFor(() => expect(sent).toEqual([{ method: "PATCH", body: { email: "new@example.test" }, match: '"4"' }]));
  expect(await within(await who()).findByText("new@example.test")).toBeInTheDocument();
  expect(screen.getByText("Saved")).toBeInTheDocument();
  expect(within(await who()).queryByLabelText("Their email address (optional)")).toBeNull();
});

test("a refused change keeps the box open and says what is wrong", async () => {
  const { user } = open();
  server.use(http.patch("/v1/cases/:caseId/instructing-parties/:id", () => apiError(422, "invalid", { fields: ["body.email"] })));
  await user.click(await within(await who()).findByRole("button", { name: "Change R. Tennant" }));
  const box = await emailBox();
  await user.clear(box);
  await user.type(box, "abc");
  await save(user);
  await waitFor(() => expect(box).toHaveAccessibleDescription(BAD));
  expect(box).toHaveValue("abc");
  expect(screen.queryByText("Saved")).toBeNull();
});

test("a saved person is removed after the expert confirms", async () => {
  const { user, sent } = open();
  await user.click(await within(await who()).findByRole("button", { name: "Remove R. Tennant" }));
  const dialog = await screen.findByRole("dialog");
  expect(sent).toEqual([]);
  await user.click(within(dialog).getByRole("button", { name: "Remove" }));
  await waitFor(() => expect(sent).toEqual([{ method: "DELETE" }]));
  await waitFor(async () => expect(within(await who()).queryByText("rt@example.test")).toBeNull());
});
