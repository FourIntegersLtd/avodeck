// N-016: a question the pack gives no views shows none, and no view is sent for it.
import { screen, waitFor } from "@testing-library/react";
import { http } from "msw";
import { expect, test } from "vitest";
import { CASE_A } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { ok, server } from "../../test/server";
import { opinionOut, Q1, serve, workspace } from "./testing";
import { WRITE_MESSAGES as M } from "./words";

test("with no views for this question there is no 'Your view' and the words are saved without one", async () => {
  const opinion = opinionOut({ body: "Start", view: "within_range", version: 2 });
  const { sent, record } = serve("launch", { workspace: workspace("launch", { views: [], legal_test: "", opinion }) });
  server.use(http.put("/v1/cases/:caseId/questions/:q/opinion", async ({ request }) => (await record(request), ok(opinionOut({ body: "Start more", version: 3 }), 3))));
  const { user } = renderAt(`/cases/${CASE_A}/opinion?q=${Q1}`);
  await user.type(await screen.findByLabelText(M["write.opinion.editor"]!), " more");
  expect(screen.queryByRole("heading", { name: M["write.opinion.view"] })).not.toBeInTheDocument();
  await user.tab();
  await waitFor(() => expect(sent.at(-1)?.body).toMatchObject({ body: "Start more", view: null }));
});
