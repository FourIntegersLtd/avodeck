// U-077: the hourly rate and currency used on invoices are shown and saved on the profile, asked once.
import { screen, waitFor, within } from "@testing-library/react";
import { expect, test } from "vitest";
import { apiError, http, HttpResponse, json, server, signedIn } from "../../test/api";
import { me } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { casePack, combination, jurisdiction, missingSteps } from "./testing";

const ROLE = "e1111111-1111-4111-8111-111111111111";
const tag = (body: object, etag = '"1"') => HttpResponse.json(body, { headers: { etag } });
const missing = () => HttpResponse.json({ error: { code: "not_found" } }, { status: 404 });
const PROFESSIONS = [
  { code: "therapist", registration_bodies: ["ZZ-REG"] },
  { code: "adviser", registration_bodies: ["ZZ-OTHER", "ZZ-THIRD"] },
];

function open(over: Record<string, unknown> = {}) {
  const pack = casePack("fixture");
  signedIn({ me: me(), pack });
  server.use(
    http.get("/v1/me/profile", async () =>
      tag({
        version: 1, full_name: "Dr Jane Morgan", profession: null, registration_body: null, registration_number: "1234567",
        specialties: [combination("fixture").specialty.code], default_jurisdiction: null, default_retention: null,
        hourly_rate: null, currency: null, professions: PROFESSIONS, missing_steps: await missingSteps(false), ...over,
      }),
    ),
    http.get("/v1/packs", () => json([combination("fixture")])),
    http.get("/v1/jurisdictions/:code", () => json(jurisdiction("fixture"))),
    http.get("/v1/me/roles", () => json([{ id: ROLE, version: 1, specialty: "zz-specialty", role_title: "Partner", setting: null, started_on: "2011-04-01", ended_on: null }])),
    http.get("/v1/me/training", () => json([])),
    http.get("/v1/me/template", missing),
    http.get("/v1/me/declaration", ({ request }) =>
      new URL(request.url).searchParams.get("jurisdiction")
        ? tag({ jurisdiction: jurisdiction("fixture").code, wording: pack.declarations, additions: [], locked: false })
        : missing(),
    ),
    http.get("/v1/me/signature/image", missing),
    http.get("/v1/me/stats/balance", () => json({ counts: {}, months: 12 })),
  );
}

const about = async () => within(await screen.findByRole("region", { name: "About you" }));
const own = jurisdiction("fixture").currency;

test("the hourly rate is saved with the pack's currency", async () => {
  open();
  let sent: unknown;
  server.use(
    http.patch("/v1/me/profile", async ({ request }) => {
      sent = await request.json();
      return tag({ hourly_rate: "180.00", currency: own }, '"2"');
    }),
  );
  const { user } = renderAt("/profile");
  const part = await about();
  expect(part.getByRole("combobox", { name: "Currency" })).toHaveValue(own);
  await user.type(part.getByLabelText(/^Your hourly rate/), "180");
  await user.click(part.getByRole("button", { name: /save/i }));
  await waitFor(() => expect(sent).toEqual({ hourly_rate: "180", currency: own }));
  expect(await part.findByText(/180/)).toBeInTheDocument();
});

test("a rate that is not a number is explained beside its box", async () => {
  open();
  server.use(http.patch("/v1/me/profile", () => apiError(422, "invalid", { fields: ["body.hourly_rate"] })));
  const { user } = renderAt("/profile");
  const part = await about();
  const rate = part.getByLabelText(/^Your hourly rate/);
  await user.type(rate, "lots");
  await user.click(part.getByRole("button", { name: /save/i }));
  await waitFor(() => expect(rate).toHaveAccessibleDescription("Type your rate as a number, for example 180."));
});
