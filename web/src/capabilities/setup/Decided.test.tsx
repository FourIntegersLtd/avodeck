// Choices decided 23 Dec: the date of birth boxes follow the pack's date order (U-074), each name box says
// whose name it is (A-08), one green button on the profile (U-070), a registration body before its number (N-040).
import { screen, waitFor, within } from "@testing-library/react";
import { expect, test } from "vitest";
import { apiError, http, HttpResponse, json, server, signedIn } from "../../test/api";
import { CASE_A, me } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { bornPart, typeBorn } from "./Born.testing";
import { caseItem, casePack, combination, inCase, jurisdiction, missingSteps } from "./testing";

type Run = "launch" | "fixture";

function details(run: Run, sent: unknown[] = []) {
  inCase(run);
  server.use(
    http.get("/v1/cases/:caseId", () => HttpResponse.json(caseItem(run), { headers: { etag: '"1"' } })),
    http.get("/v1/cases/:caseId/instructions", () => json([])),
    http.get("/v1/cases/:caseId/parties", () => json([])),
    http.get("/v1/cases/:caseId/instructing-parties", () => json({ current: [], history: [], joint: false })),
    http.get("/v1/cases/:caseId/prefill", () => json({ reading: false, rejected: 0, suggestions: [] })),
    http.get("/v1/cases/:caseId/subject", () => json({ identity_recorded: false, date_of_birth_recorded: false })),
    http.put("/v1/cases/:caseId/subject/identity", async ({ request }) => {
      sent.push(await request.json());
      return apiError(422, "invalid", { fields: ["body.date_of_birth"] });
    }),
  );
  return renderAt(`/cases/${CASE_A}/details`);
}

const born = async () => within(await screen.findByRole("region", { name: "Who is this about?" })).getByRole("group", { name: "Date of birth" });

test.each([
  ["launch", ["Day", "Month", "Year"], "03/04/1960", /Write the date like this: 04\/03\/1961/],
  ["fixture", ["Month", "Day", "Year"], "04/03/1960", /Write the date like this: 03\/04\/1961/],
] as const)("the %s pack's date order sets the date of birth boxes, what is sent and the refusal", async (run, order, written, refusal) => {
  const sent: unknown[] = [];
  const { user } = details(run, sent);
  const group = await born();
  expect([...group.querySelectorAll("label")].map((l) => l.textContent)).toEqual(order);
  await user.type(within(screen.getByRole("region", { name: "Who is this about?" })).getByLabelText("Name of the person this is about"), "Zelda Quuxmore");
  await typeBorn(user, "3", "4", "1960");
  await user.clear(bornPart("day"));
  await user.type(bornPart("day"), "03");
  await user.clear(bornPart("month"));
  await user.type(bornPart("month"), "04");
  await user.click(screen.getByRole("button", { name: "Save case details" }));
  await waitFor(() => expect(sent).toEqual([expect.objectContaining({ date_of_birth: written })]));
  const first = group.querySelector("input")!;
  await waitFor(() => expect(first).toHaveAccessibleDescription(refusal));
  expect(first).toHaveFocus();
});

test("each name box says whose name it is", async () => {
  const { user } = details("launch");
  const who = await screen.findByRole("region", { name: "Who instructed you?" });
  if (!within(who).queryAllByRole("textbox").length) await user.click(within(who).getByRole("button", { name: /Add/ }));
  expect(within(who).getByLabelText("Name of the person who instructed you")).toBeInTheDocument();
  expect(screen.getByLabelText("Name of the person this is about")).toBeInTheDocument();
  expect(screen.queryByLabelText("Their name")).toBeNull();
});

const missing = () => HttpResponse.json({ error: { code: "not_found" } }, { status: 404 });

function profile(sent: unknown[]) {
  const pack = casePack("launch");
  signedIn({ me: me(), pack });
  server.use(
    http.get("/v1/me/profile", async () =>
      HttpResponse.json(
        {
          full_name: "Dr Jane Morgan", profession: pack.profession, professions: [{ code: pack.profession, registration_bodies: ["ZZ Body A", "ZZ Body B"] }],
          registration_body: null, registration_number: "", specialties: [combination("launch").specialty.code],
          default_jurisdiction: jurisdiction("launch").code, default_retention: null, hourly_rate: null, currency: null,
          missing_steps: await missingSteps(false),
        },
        { headers: { etag: '"1"' } },
      ),
    ),
    http.patch("/v1/me/profile", async ({ request }) => {
      sent.push(await request.json());
      return json({});
    }),
    http.get("/v1/packs", () => json([combination("launch")])),
    http.get("/v1/jurisdictions/:code", () => json(jurisdiction("launch"))),
    http.get("/v1/me/roles", () => json([])),
    http.get("/v1/me/training", () => json([])),
    http.get("/v1/me/template", missing),
    http.get("/v1/me/declaration", missing),
    http.get("/v1/me/signature/image", missing),
  );
  return renderAt("/profile");
}

// R4-09: the server holds the rule; the screen shows its refusal beside the box.
test("a registration body the server refuses is asked for beside its box", async () => {
  const sent: unknown[] = [];
  const { user } = profile(sent);
  server.use(
    http.patch("/v1/me/profile", async ({ request }) => {
      sent.push(await request.json());
      return json({ error: { code: "invalid", fields: ["registration_body"] } }, 422);
    }),
  );
  const about = await screen.findByRole("region", { name: "About you" });
  await user.type(within(about).getByLabelText("Registration number"), "1234567");
  await user.click(within(about).getByRole("button", { name: "Save your details" }));
  const body = within(about).getByLabelText("Registered with");
  await waitFor(() => expect(body).toHaveAccessibleDescription("Choose who you're registered with first."));
  expect(body).toHaveFocus();
  expect(sent).toHaveLength(1);
});

test("the profile has one green button", async () => {
  const { user, container } = profile([]);
  const roles = await screen.findByRole("region", { name: "Where you've practised" });
  await user.click(within(roles).getByRole("button", { name: "Add a role" }));
  const plain = [...container.querySelectorAll(".av-button")].filter((b) => !/av-button--(secondary|outline|quiet|link|danger)/.test(b.className));
  expect(plain.map((b) => b.textContent)).toEqual(["Done for now"]);
});
