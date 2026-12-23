// S04 New case asks for the files and a short name only (decision 0043). Progress shows inside the box that is
// uploading, a file can be removed, and "Prepare my bundle" is refused without records and a name.
import { screen, waitFor, within } from "@testing-library/react";
import { expect, test } from "vitest";
import { t } from "../../foundation/i18n";
import { apiError, http, HttpResponse, json, server, signedIn } from "../../test/api";
import { CASE_B, me } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { hold } from "./busyTesting";
import { caseItem, casePack, combination, jurisdiction } from "./testing";

const DOC = "b7777777-7777-4777-8777-777777777777";

function open(calls: string[], sent: Record<string, unknown> = {}) {
  signedIn({ me: me(), pack: casePack("launch") });
  server.use(
    http.get("/v1/packs", () => json([combination("launch")])),
    http.get("/v1/jurisdictions/:code", () => json(jurisdiction("launch"))),
    http.post("/v1/cases", () => {
      calls.push("create");
      return HttpResponse.json(caseItem("launch", { id: CASE_B }), { status: 201, headers: { etag: '"1"' } });
    }),
    http.patch("/v1/cases/:caseId", async ({ request }) => {
      sent.patch = await request.json();
      calls.push("patch");
      return HttpResponse.json(caseItem("launch", { id: CASE_B }), { headers: { etag: '"2"' } });
    }),
    http.post("/v1/cases/:caseId/uploads", () => json({ upload_id: "a6666666-6666-4666-8666-666666666666", chunk_size: 8_388_608, chunk_count: 1 }, 201)),
    http.put("/v1/uploads/:id/chunks/:n", () => new HttpResponse(null, { status: 204 })),
    http.post("/v1/uploads/:id/complete", () => json({ document_id: DOC })),
    http.get("/v1/cases/:caseId/files", () => json([])),
    http.delete("/v1/cases/:caseId/documents/:documentId", ({ params }) => {
      calls.push(`delete:${String(params.documentId)}`);
      return new HttpResponse(null, { status: 204 });
    }),
    http.post("/v1/cases/:caseId/process", () => {
      calls.push("process");
      return json({ job_id: "f1111111-1111-4111-8111-111111111111" }, 202);
    }),
  );
}

const pdf = (name: string) => new File([new Uint8Array(10)], name, { type: "application/pdf" });
const recordsBox = () => screen.getByText("Medical records").closest(".av-dropzone") as HTMLElement;
const addRecords = (user: ReturnType<typeof renderAt>["user"]) => user.upload(recordsBox().querySelector("input[type=file]") as HTMLInputElement, pdf("gp.pdf"));

test("the screen asks for the files and a short name, and nothing the letter can tell us", async () => {
  open([]);
  renderAt("/cases/new");
  expect(await screen.findByLabelText("A short name for the case")).toBeInTheDocument();
  expect(screen.queryByRole("radiogroup")).toBeNull();
  expect(screen.queryByLabelText("When is your report due?")).toBeNull();
  expect(screen.queryByLabelText("Who instructed you?")).toBeNull();
  expect(screen.queryByLabelText("Were you told anything by phone that isn't in the letter?")).toBeNull();
  expect(document.querySelector(".av-setup-star")).toBeNull();
});

test("Prepare my bundle with nothing added says what is missing beside each box and sends nothing", async () => {
  const calls: string[] = [];
  open(calls);
  const { user } = renderAt("/cases/new");
  await user.click(await screen.findByRole("button", { name: "Prepare my bundle" }));
  expect(screen.getByLabelText("A short name for the case")).toHaveAccessibleDescription(/Give the case a short name\./);
  expect(within(recordsBox()).getByText("Add the medical records.")).toBeInTheDocument();
  expect(screen.getByText(t("errors.check_fields"))).toBeInTheDocument();
  expect(calls).toEqual([]);
});

test("with records and a name it starts the bundle and goes to the case details", async () => {
  const calls: string[] = [];
  const sent: Record<string, unknown> = {};
  open(calls, sent);
  const { user, router } = renderAt("/cases/new");
  await screen.findByLabelText("A short name for the case");
  await addRecords(user);
  await within(recordsBox()).findByText("gp.pdf");
  await user.type(screen.getByLabelText("A short name for the case"), "Mrs B");
  await user.click(screen.getByRole("button", { name: "Prepare my bundle" }));
  await waitFor(() => expect(router.state.location.pathname).toBe(`/cases/${CASE_B}/details`));
  expect(calls).toEqual(["create", "patch", "process"]);
  expect(sent.patch).toEqual({ label: "Mrs B" });
});

test("while a file is sent its box names it and offers to stop it", async () => {
  open([]);
  const h = hold();
  server.use(http.put("/v1/uploads/:id/chunks/:n", async () => (await h.enter(), new HttpResponse(null, { status: 204 }))));
  const { user } = renderAt("/cases/new");
  await screen.findByLabelText("A short name for the case");
  try {
    await addRecords(user);
    expect(await within(recordsBox()).findByRole("button", { name: "Stop and remove gp.pdf" })).toBeInTheDocument();
    expect(within(recordsBox()).getByRole("status")).toBeInTheDocument();
  } finally {
    h.release();
  }
});

test("a file that was added can be removed", async () => {
  const calls: string[] = [];
  open(calls);
  const { user } = renderAt("/cases/new");
  await screen.findByLabelText("A short name for the case");
  await addRecords(user);
  await user.click(await within(recordsBox()).findByRole("button", { name: "Remove gp.pdf" }));
  await waitFor(() => expect(within(recordsBox()).queryByText("gp.pdf")).toBeNull());
  expect(calls).toContain(`delete:${DOC}`);
});

// The pipeline moves the case on while the screen is open, and each move makes its ETag old.
for (const press of ["Prepare my bundle", "Save and finish later"]) {
  test(`${press}: a case that has moved on is read again and the name saved once more`, async () => {
    const calls: string[] = [];
    open(calls);
    const matches: (string | null)[] = [];
    server.use(
      http.get("/v1/cases/:caseId", () => HttpResponse.json(caseItem("launch", { id: CASE_B }), { headers: { etag: '"7"' } })),
      http.patch("/v1/cases/:caseId", ({ request }) => {
        matches.push(request.headers.get("if-match"));
        return matches.length === 1 ? apiError(412, "stale") : HttpResponse.json(caseItem("launch", { id: CASE_B }), { headers: { etag: '"8"' } });
      }),
    );
    const { user, router } = renderAt("/cases/new");
    await screen.findByLabelText("A short name for the case");
    await addRecords(user);
    await within(recordsBox()).findByText("gp.pdf");
    await user.type(screen.getByLabelText("A short name for the case"), "Mrs B");
    await user.click(screen.getByRole("button", { name: press }));
    await waitFor(() => expect(router.state.location.pathname).not.toBe("/cases/new"));
    expect(matches).toEqual(['"1"', '"7"']);
  });
}

test("a name refused as old twice is said, and is not tried a third time", async () => {
  open([]);
  let tries = 0;
  server.use(
    http.get("/v1/cases/:caseId", () => HttpResponse.json(caseItem("launch", { id: CASE_B }), { headers: { etag: '"7"' } })),
    http.patch("/v1/cases/:caseId", () => ((tries += 1), apiError(412, "stale"))),
  );
  const { user, router } = renderAt("/cases/new");
  await screen.findByLabelText("A short name for the case");
  await addRecords(user);
  await within(recordsBox()).findByText("gp.pdf");
  await user.type(screen.getByLabelText("A short name for the case"), "Mrs B");
  await user.click(screen.getByRole("button", { name: "Prepare my bundle" }));
  expect(await screen.findByRole("alert")).toBeInTheDocument();
  expect(tries).toBe(2);
  expect(router.state.location.pathname).toBe("/cases/new");
});
