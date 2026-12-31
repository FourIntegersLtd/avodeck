// S02 after the 22 Dec 2026 audit (U-001, U-018, U-028, U-070): professions and registration bodies are
// chosen from the pack's lists, errors sit beside their boxes, a failed save never reads "All changes
// saved", removing asks first, and the declaration is there even before a default jurisdiction is set.
import { screen, waitFor, within } from "@testing-library/react";
import { expect, test } from "vitest";
import { http, HttpResponse, json, server, signedIn } from "../../test/api";
import { me } from "../../test/fixtures";
import { axeViolations, renderAt } from "../../test/render";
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
const roles = async () => within(await screen.findByRole("region", { name: "Where you've practised" }));

test("profession and the registration body are chosen from the pack's lists", async () => {
  open();
  let sent: unknown;
  server.use(
    http.patch("/v1/me/profile", async ({ request }) => {
      sent = await request.json();
      return tag({}, '"2"');
    }),
  );
  const { user, container } = renderAt("/profile");
  const part = await about();
  const profession = part.getByRole("combobox", { name: "Profession" });
  await user.selectOptions(profession, "adviser");
  const body = part.getByRole("combobox", { name: "Registered with" });
  expect(within(body).queryByRole("option", { name: "ZZ-REG" })).toBeNull();
  await user.selectOptions(body, "ZZ-THIRD");
  await user.click(part.getByRole("button", { name: "Save your details" }));
  await waitFor(() => expect(sent).toEqual({ profession: "adviser", registration_body: "ZZ-THIRD" }));
  expect(await axeViolations(container)).toEqual([]);
});

test("a refused box is named beside it, with one line by the button, and nothing reads as all saved", async () => {
  open({ registration_body: "ZZ Body" }); // a number is only saved once its body is chosen (decided 23 Dec, N-040)
  server.use(
    http.post("/v1/me/training", () => json({ id: "n", title: "Course", year: null }, 201)),
    http.patch("/v1/me/profile", () => HttpResponse.json({ error: { code: "invalid", fields: ["body.registration_number"] } }, { status: 422 })),
  );
  const { user } = renderAt("/profile");
  const training = within(await screen.findByRole("region", { name: "Expert training" }));
  await user.click(training.getByRole("button", { name: "Add training" }));
  await user.type(training.getByLabelText("Course name"), "Course");
  await user.click(training.getByRole("button", { name: "Add this course" }));
  expect(await screen.findByText("All changes saved")).toBeInTheDocument();

  const part = await about();
  await user.type(part.getByLabelText("Registration number"), "9");
  await user.click(part.getByRole("button", { name: "Save your details" }));
  await waitFor(() => expect(part.getByLabelText("Registration number")).toHaveAttribute("aria-invalid", "true"));
  expect(screen.queryByText("All changes saved")).toBeNull();
});

test("a role that starts in the future is refused before it is sent", async () => {
  open();
  let posted = false;
  server.use(http.post("/v1/me/roles", () => ((posted = true), json({}, 201))));
  const { user } = renderAt("/profile");
  const part = await roles();
  await user.click(part.getByRole("button", { name: /Add another role/ }));
  await user.type(part.getByLabelText("Your role"), "Locum");
  await user.type(part.getByLabelText("From"), "2099-01-01");
  await user.click(part.getByRole("button", { name: "Add this role" }));
  expect(await part.findByText("This date is in the future. Choose today or an earlier day.")).toBeInTheDocument();
  expect(posted).toBe(false);
});

test("an empty role form says what is missing in our own words", async () => {
  open();
  const { user } = renderAt("/profile");
  const part = await roles();
  await user.click(part.getByRole("button", { name: /Add another role/ }));
  await user.click(part.getByRole("button", { name: "Add this role" }));
  expect(part.getByText("Type your role.")).toBeInTheDocument();
  expect(part.getByText("Choose the date you started.")).toBeInTheDocument();
});

test("removing a role asks first", async () => {
  open();
  let deleted = false;
  server.use(http.delete(`/v1/me/roles/${ROLE}`, () => ((deleted = true), new HttpResponse(null, { status: 204 }))));
  const { user } = renderAt("/profile");
  const part = await roles();
  await user.click(part.getByRole("button", { name: "Edit Partner" }));
  await user.click(part.getByRole("button", { name: "Remove Partner" }));
  const dialog = await screen.findByRole("dialog");
  await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
  expect(deleted).toBe(false);
  await user.click(part.getByRole("button", { name: "Remove Partner" }));
  await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Remove" }));
  await waitFor(() => expect(deleted).toBe(true));
});

test("the summary keeps profession and number, and the note does not claim typing saves", async () => {
  open({ profession: "therapist", registration_body: "ZZ-REG", missing_steps: ["training"] });
  renderAt("/profile");
  const part = await about();
  expect(part.getByText("Therapist")).toBeInTheDocument();
  expect(part.getByText("ZZ-REG · 1234567")).toBeInTheDocument();
  expect(screen.queryByText(/saves as you type/)).toBeNull();
});

test("the declaration shows in its step before a default jurisdiction is chosen", async () => {
  open();
  renderAt("/profile");
  const part = within(await screen.findByRole("region", { name: "Declaration and signature" }));
  expect(part.getByRole("button", { name: "Review wording" })).toBeInTheDocument();
});

test("the signature step gives its instruction once", async () => {
  open();
  const { user } = renderAt("/profile");
  const part = within(await screen.findByRole("region", { name: "Declaration and signature" }));
  await user.click(part.getByRole("button", { name: /Add your signature/ }));
  expect(part.getAllByText(/upload a photo of it/)).toHaveLength(1);
});
