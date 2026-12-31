// N-041: one rule for "answered", said on the screen, and the count follows each save without a reload.
import { screen, waitFor } from "@testing-library/react";
import { expect, test } from "vitest";
import { CASE_A } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { http, json, server } from "../../test/api";
import { ok, opinionOut, progress, Q1, serve, workspace } from "./testing";

const url = `/cases/${CASE_A}/opinion?q=${Q1}`;
const box = () => screen.findByLabelText("Your opinion on this question");

function counting() {
  const stub = serve("launch", { workspace: workspace("launch", { opinion: opinionOut({ body: "Start", version: 1, lint: [] }) }) });
  let answered = 0;
  server.use(
    http.get("/v1/cases/:caseId/write-progress", () => json(progress({ answered }))),
    http.put("/v1/cases/:caseId/questions/:q/opinion", async ({ request }) => {
      await stub.record(request);
      answered = 1;
      return ok(opinionOut({ body: "Start My words.", version: 2 }), 2);
    }),
  );
  return stub;
}

test("the count of answered questions follows a save without a reload", async () => {
  counting();
  const { user } = renderAt(url);
  expect(await screen.findByText("0 of 2 questions answered")).toBeInTheDocument();
  await user.type(await box(), "My words.");
  await user.tab();
  expect(await screen.findByText("1 of 2 questions answered")).toBeInTheDocument();
});

test("the screen says a view is needed, and choosing one is saved at once", async () => {
  const stub = counting();
  const { user } = renderAt(url);
  expect(await screen.findByText("A question is answered once you have written your words and chosen your view.")).toBeInTheDocument();
  await user.type(await box(), "My words.");
  await user.tab();
  await waitFor(() => expect(stub.sent).toHaveLength(1));
  const view = workspace("launch").views[0]!;
  await user.click(screen.getByRole("radio", { name: view.label }));
  await waitFor(() => expect(stub.sent.at(-1)?.body).toMatchObject({ view: view.code }), { timeout: 1000 });
});

test("where there is no view to choose, the screen asks only for the words", async () => {
  serve("launch", { workspace: workspace("launch", { views: [], legal_test: "" }) });
  renderAt(url);
  expect(await screen.findByText("A question is answered once you have written your words.")).toBeInTheDocument();
});
