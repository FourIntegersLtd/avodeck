// A-04: getting about screen 15. Any question is one click away, earlier versions are brought into view and say
// which one is the current one, and "Your view" is written once.
import { screen, waitFor, within } from "@testing-library/react";
import { expect, test } from "vitest";
import { http, json, server } from "../../test/api";
import { CASE_A } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { opinionOut, Q1, Q2, serve, workspace } from "./testing";
import { WRITE_MESSAGES as M } from "./words";

const version = (n: number, body: string) => ({
  version_no: n, body, citation_refs: [], clip_refs: [], view: null, provisional: false, test_text: null, restored_from: null, saved_by: null, saved_at: "2026-10-18T09:00:00Z",
});

test("the second question links back to the first, and every question has its own tab", async () => {
  serve("launch", { workspace: workspace("launch", { question_id: Q2 }) });
  renderAt(`/cases/${CASE_A}/opinion?q=${Q2}`);
  const tabs = await screen.findByRole("navigation", { name: M["write.opinion.questions"] });
  expect(within(tabs).getAllByRole("link").map((a) => a.getAttribute("href"))).toEqual([`/cases/${CASE_A}/opinion?q=${Q1}`, `/cases/${CASE_A}/opinion?q=${Q2}`]);
  expect(screen.getByRole("link", { name: M["write.opinion.previous"] })).toHaveAttribute("href", `/cases/${CASE_A}/opinion?q=${Q1}`);
});

test("the first question has no previous question", async () => {
  serve("launch");
  renderAt(`/cases/${CASE_A}/opinion?q=${Q1}`);
  await screen.findByRole("navigation", { name: M["write.opinion.questions"] });
  expect(screen.queryByRole("link", { name: M["write.opinion.previous"] })).not.toBeInTheDocument();
});

test("'Earlier versions' takes you to them, and the current one says why it cannot be brought back", async () => {
  serve("launch", { workspace: workspace("launch", { opinion: opinionOut({ body: "Second.", version: 2 }) }) });
  server.use(http.get("/v1/cases/:caseId/opinions/:o/versions", () => json({ versions: [version(2, "Second."), version(1, "First.")] } as never)));
  const { user } = renderAt(`/cases/${CASE_A}/opinion?q=${Q1}`);
  await user.click(await screen.findByRole("button", { name: M["write.opinion.versions"] }));
  await waitFor(() => expect(screen.getByRole("heading", { name: M["write.opinion.versions"] })).toHaveFocus());
  const current = (await screen.findByText(/^Version 2,/)).parentElement!;
  expect(current).toHaveTextContent(M["write.opinion.version_current"]!);
  expect(within(current).queryByRole("button")).not.toBeInTheDocument();
  expect(screen.getByText(/^Version 1,/).parentElement).not.toHaveTextContent(M["write.opinion.version_current"]!);
});

test("'Your view' is written once on the screen", async () => {
  serve("launch");
  renderAt(`/cases/${CASE_A}/opinion?q=${Q1}`);
  await screen.findByRole("heading", { name: M["write.opinion.view"] });
  const read = screen.getAllByText(M["write.opinion.view"]!).filter((el) => !el.closest(".av-visually-hidden"));
  expect(read).toHaveLength(1);
});
