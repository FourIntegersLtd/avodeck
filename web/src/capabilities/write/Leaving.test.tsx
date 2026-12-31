// N-042: leaving a question saves what was typed first, however the question is left.
import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { expect, test } from "vitest";
import { apiError, http, server } from "../../test/api";
import { CASE_A } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { ok, opinionOut, Q1, serve } from "./testing";
import { WRITE_MESSAGES as M } from "./words";

const url = `/cases/${CASE_A}/opinion?q=${Q1}`;
const editor = () => screen.findByLabelText(M["write.opinion.editor"]!) as Promise<HTMLTextAreaElement>;
const next = () => screen.getByRole("link", { name: M["write.opinion.next"]! });
type Sent = { body: string; path: string; ifMatch: string | null };

/** Records every PUT; `answer` decides what each one gets (by its number, from 1). */
function saves(answer: (n: number) => Promise<Response> | Response = (n) => ok(opinionOut({ version: n }), n)) {
  const sent: Sent[] = [];
  server.use(
    http.put("/v1/cases/:caseId/questions/:q/opinion", async ({ request, params }) => {
      const body = ((await request.json()) as { body: string }).body;
      sent.push({ body, path: String(params.q), ifMatch: request.headers.get("if-match") });
      return answer(sent.length);
    }),
  );
  return sent;
}

test("going to the next question before the autosave is due saves what was typed", async () => {
  serve("launch");
  const sent = saves();
  renderAt(url);
  fireEvent.change(await editor(), { target: { value: "My words on the first question." } });
  fireEvent.click(next());
  await waitFor(() => expect(sent).toHaveLength(1), { timeout: 2000 });
  expect(sent[0]).toEqual({ body: "My words on the first question.", path: Q1, ifMatch: '"0"' });
});

test("words typed while a save is on its way are saved after it, when the question is left", async () => {
  serve("launch");
  let release = () => {};
  const held = new Promise<void>((r) => (release = r));
  const sent = saves(async (n) => {
    if (n === 1) await held;
    return ok(opinionOut({ version: n }), n);
  });
  const { user } = renderAt(url);
  const box = await editor();
  await user.type(box, "First.");
  await user.tab(); // the save starts and is held
  await waitFor(() => expect(sent).toHaveLength(1));
  fireEvent.change(box, { target: { value: "First. Second." } });
  fireEvent.click(next());
  release();
  await waitFor(() => expect(sent).toHaveLength(2), { timeout: 2000 });
  expect(sent[1]).toEqual({ body: "First. Second.", path: Q1, ifMatch: '"1"' });
});

test("if saving on the way out fails, the words are still there on return", async () => {
  serve("launch");
  saves(() => apiError(500, "server_error"));
  const { router } = renderAt(url);
  fireEvent.change(await editor(), { target: { value: "Words that must not be lost." } });
  fireEvent.click(next());
  await screen.findByRole("heading", { name: "Second question." });
  await act(() => router.navigate(url));
  await waitFor(async () => expect((await editor()).value).toBe("Words that must not be lost."));
});

test("closing the tab with unsaved words asks first", async () => {
  serve("launch");
  saves();
  renderAt(url);
  fireEvent.change(await editor(), { target: { value: "Not saved yet." } });
  const leaving = new Event("beforeunload", { cancelable: true });
  window.dispatchEvent(leaving);
  expect(leaving.defaultPrevented).toBe(true);
});
