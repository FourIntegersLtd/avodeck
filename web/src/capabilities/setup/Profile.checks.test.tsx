// S02 after the 23 Dec 2026 re-audit (N-040): an empty save says what is needed and sends nothing, and a
// registration number the server refuses is said beside its box, never "Saved".
import { screen, waitFor, within } from "@testing-library/react";
import { expect, test } from "vitest";
import { apiError, http, HttpResponse, json, server, signedIn } from "../../test/api";
import { me } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { casePack, combination, jurisdiction, missingSteps } from "./testing";

const missing = () => HttpResponse.json({ error: { code: "not_found" } }, { status: 404 });

function open(over: Record<string, unknown> = {}) {
  const pack = casePack("fixture");
  signedIn({ me: me(), pack });
  const sent: unknown[] = [];
  server.use(
    http.get("/v1/me/profile", async () =>
      HttpResponse.json(
        {
          version: 1, full_name: "", profession: null, registration_body: null, registration_number: null,
          specialties: [], default_jurisdiction: null, default_retention: null, hourly_rate: null, currency: null,
          professions: [], missing_steps: await missingSteps(false), ...over,
        },
        { headers: { etag: '"1"' } },
      ),
    ),
    http.patch("/v1/me/profile", async ({ request }) => {
      sent.push(await request.json());
      return apiError(422, "invalid", { fields: ["registration_number"] });
    }),
    http.get("/v1/packs", () => json([combination("fixture")])),
    http.get("/v1/jurisdictions/:code", () => json(jurisdiction("fixture"))),
    http.get("/v1/me/roles", () => json([])),
    http.get("/v1/me/training", () => json([])),
    http.get("/v1/me/template", missing),
    http.get("/v1/me/declaration", missing),
    http.get("/v1/me/signature/image", missing),
    http.get("/v1/me/stats/balance", () => json({ counts: {}, months: 12 })),
  );
  return { ...renderAt("/profile"), sent };
}

const about = async () => within(await screen.findByRole("region", { name: "About you" }));

test("saving an empty form says what is needed and saves nothing", async () => {
  const { user, sent } = open();
  const part = await about();
  await user.click(part.getByRole("button", { name: "Save your details" }));
  expect(await part.findByText("Nothing was saved. Add your full name, registration number and specialty.")).toBeInTheDocument();
  expect(part.getByLabelText("Full name")).toHaveAccessibleDescription("Add your full name.");
  expect(part.getByLabelText("Registration number")).toHaveAccessibleDescription("Add your registration number.");
  expect(sent).toEqual([]);
  expect(screen.queryByText("Saved")).toBeNull();
});

test("a number that is not in the body's form is said beside the box", async () => {
  const { user } = open();
  const part = await about();
  const box = part.getByLabelText("Registration number");
  await user.type(box, "abc");
  await user.click(part.getByRole("button", { name: "Save your details" }));
  await waitFor(() => expect(box).toHaveAttribute("aria-invalid", "true"));
  expect(box).toHaveAccessibleDescription("That number isn't in the form your registration body uses. Please check it.");
  expect(box).toHaveValue("abc");
  expect(screen.queryByText("Saved")).toBeNull();
});

test("a refused save moves to the first box that is wrong, and its error goes when it is typed in", async () => {
  const { user } = open();
  const part = await about();
  await user.click(part.getByRole("button", { name: "Save your details" }));
  const name = part.getByLabelText("Full name");
  await waitFor(() => expect(name).toHaveFocus());
  await user.type(name, "Alex");
  expect(name).not.toHaveAttribute("aria-invalid");
  expect(name).toHaveFocus();
});
