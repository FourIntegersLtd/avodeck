// N-026 and U-033: a refused save moves to the box, the error goes once it is fixed, the identifier check says
// what is wrong itself, and no box turns red before anyone has typed in it.
import { screen, waitFor, within } from "@testing-library/react";
import { expect, test } from "vitest";
import { t } from "../../foundation/i18n";
import { http, HttpResponse, json, server, signedIn } from "../../test/api";
import { CASE_A } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { me } from "../../test/fixtures";
import { caseItem, casePack, combination, inCase, jurisdiction } from "./testing";

function details() {
  inCase("launch");
  const checks: unknown[] = [];
  server.use(
    http.get("/v1/cases/:caseId", () => HttpResponse.json(caseItem("launch"), { headers: { etag: '"3"' } })),
    http.get("/v1/cases/:caseId/instructions", () => json([])),
    http.get("/v1/cases/:caseId/parties", () => json([])),
    http.get("/v1/cases/:caseId/instructing-parties", () => json({ current: [], history: [], joint: false })),
    http.get("/v1/cases/:caseId/subject", () => json({ identity_recorded: false, date_of_birth_recorded: false })),
    http.get("/v1/cases/:caseId/prefill", () => json({ reading: false, rejected: 0, suggestions: [] })),
    http.post("/v1/cases/duplicate-check", async ({ request }) => {
      checks.push(await request.json());
      return json({ matches: [] });
    }),
  );
  return { ...renderAt(`/cases/${CASE_A}/details`), checks };
}

test("a refused save moves to the box, and its error and the bottom line go when it is fixed", async () => {
  const { user } = details();
  await user.type(await screen.findByLabelText("Their email address (optional)"), "rees@example.test");
  await user.click(screen.getByRole("button", { name: "Save case details" }));
  const who = within(screen.getByRole("region", { name: "Who instructed you?" }));
  const name = who.getByLabelText("Name of the person who instructed you", { selector: "input" });
  await waitFor(() => expect(name).toHaveFocus());
  await user.type(name, "Ms Rees");
  expect(name).not.toHaveAttribute("aria-invalid");
  expect(name).toHaveFocus();
  await user.type(who.getByLabelText("Firm or organisation"), "Rees & Co");
  expect(screen.queryByText(t("errors.check_fields"))).toBeNull();
});

test("Check with nothing typed says what is needed beside the box and asks nothing", async () => {
  const { user, checks } = details();
  const region = within(await screen.findByRole("region", { name: t("setup.same_person.title") }));
  const box = region.getByRole("textbox");
  await user.click(region.getByRole("button", { name: t("setup.same_person.check") }));
  expect(box).toHaveAccessibleDescription("Type the number first.");
  expect(box).toHaveFocus();
  expect(box).not.toBeRequired();
  expect(checks).toEqual([]);
  await user.type(box, "1");
  expect(box).not.toHaveAttribute("aria-invalid");
});

test("on the conflict check nothing is red before it is typed in, and the first unanswered question gets focus", async () => {
  inCase("launch");
  const question = (key: string) => ({ key, text: `Question ${key}?`, detail_required: true, answer: null, detail: null });
  server.use(
    http.get("/v1/cases/:caseId/conflicts", () =>
      json({
        questions: [question("a"), question("b")],
        complete: false,
        paragraph: null,
        coverage_question: null,
        coverage: { status: "unknown", period_start: null, period_end: null },
        other_cases: { checked: 0, matches: 0, organisations: [] },
        warnings: [],
        declared_at: null,
        outcome: null,
      }),
    ),
  );
  const { user } = renderAt(`/cases/${CASE_A}/conflicts`);
  const first = within(await screen.findByRole("radiogroup", { name: "Question a?" }));
  const second = within(screen.getByRole("radiogroup", { name: "Question b?" }));
  const confirm = () => user.click(screen.getByRole("button", { name: t("setup.conflicts.confirm") }));
  await confirm();
  await waitFor(() => expect(first.getByRole("radio", { name: "Yes" })).toHaveFocus());
  await user.click(first.getByRole("radio", { name: "Yes" }));
  expect(screen.getByRole("textbox")).not.toHaveAttribute("aria-invalid");
  await user.click(second.getByRole("radio", { name: "No" }));
  expect(screen.queryByText(t("setup.conflicts.answer_all"))).toBeNull();
  await confirm();
  await waitFor(() => expect(screen.getByRole("textbox")).toHaveFocus());
  expect(screen.getByRole("textbox")).toHaveAttribute("aria-invalid", "true");
});

test("preparing a new case with no name moves to the name box", async () => {
  signedIn({ me: me(), pack: casePack("launch") });
  server.use(
    http.get("/v1/packs", () => json([combination("launch")])),
    http.get("/v1/jurisdictions/:code", () => json(jurisdiction("launch"))),
  );
  const { user } = renderAt("/cases/new");
  await user.click(await screen.findByRole("button", { name: t("setup.new_case.prepare") }));
  await waitFor(() => expect(document.querySelector('[aria-invalid="true"]')).toHaveFocus());
});
