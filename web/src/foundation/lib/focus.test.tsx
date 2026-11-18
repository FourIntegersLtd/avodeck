// Whether focused review is on for a case (decision 0039, amended): the staff flag AND the expert's choice. The server
// works it out (`GET /v1/cases/{id}/focus-choice`); the browser only shows what it is told. Until the answer arrives,
// when it cannot be loaded, or with no case, it reads as off, so unfinished work never shows by accident.
import { screen } from "@testing-library/react";
import { expect, test } from "vitest";
import { apiError, http, json, server } from "../../test/api";
import { renderUi } from "../../test/render";
import { useFocusChoice, useFocusOn } from "./focus";
import { api, unwrap } from "../platform-client";
import { clearResourceCache } from "./resourceCache";

const CASE = "11111111-1111-4111-8111-111111111111";
const OTHER = "22222222-2222-4222-8222-222222222222";

function Probe({ caseId }: { caseId: string | undefined }) {
  return <p data-testid="out">{useFocusOn(caseId) ? "on" : "off"}</p>;
}

const answer = (over: Record<string, unknown>) => ({
  available: true,
  case_choice: null,
  account_default: false,
  on: false,
  set_by: null,
  set_at: null,
  ...over,
});

test("it is on when the server says the case is on, and each case is asked for on its own", async () => {
  clearResourceCache();
  server.use(
    http.get("/v1/cases/:caseId/focus-choice", ({ params }) => json(answer({ on: params.caseId === CASE }))),
  );
  renderUi(
    <>
      <Probe caseId={CASE} />
      <Probe caseId={OTHER} />
    </>,
  );
  expect((await screen.findAllByText("on")).length).toBe(1);
  expect(screen.getAllByText("off").length).toBe(1);
});

test("it does not decide anything itself: the flag, the choice and the default are the server's", async () => {
  clearResourceCache();
  server.use(http.get("/v1/cases/:caseId/focus-choice", () => json(answer({ available: true, case_choice: true, account_default: true, on: false }))));
  renderUi(<Probe caseId={CASE} />);
  await new Promise((r) => setTimeout(r, 50));
  expect(screen.getByTestId("out").textContent).toBe("off");
});

test("it is off until the answer arrives, when it cannot be loaded, and with no case", async () => {
  clearResourceCache();
  server.use(http.get("/v1/cases/:caseId/focus-choice", () => new Promise(() => {})));
  const { unmount } = renderUi(<Probe caseId={CASE} />);
  expect(screen.getByTestId("out").textContent).toBe("off");
  unmount();
  clearResourceCache();
  server.use(http.get("/v1/cases/:caseId/focus-choice", () => apiError(500, "server_error")));
  const failing = renderUi(<Probe caseId={CASE} />);
  await new Promise((r) => setTimeout(r, 50));
  expect(screen.getByTestId("out").textContent).toBe("off");
  failing.unmount();
  let asked = false;
  server.use(http.get("/v1/cases/:caseId/focus-choice", () => ((asked = true), json(answer({ on: true })))));
  renderUi(<Probe caseId={undefined} />);
  await new Promise((r) => setTimeout(r, 50));
  expect(screen.getByTestId("out").textContent).toBe("off");
  expect(asked).toBe(false);
});

function Parts({ caseId }: { caseId: string }) {
  const found = useFocusChoice(caseId);
  return <p data-testid="parts">{found.data ? `${found.data.available}|${found.data.case_choice}|${found.data.account_default}` : "none"}</p>;
}

test("the parts (flag on, the case's choice, the account default) are there for the setup screen's switch", async () => {
  clearResourceCache();
  server.use(http.get("/v1/cases/:caseId/focus-choice", () => json(answer({ case_choice: false, account_default: true }))));
  renderUi(<Parts caseId={CASE} />);
  expect(await screen.findByText("true|false|true")).toBeInTheDocument();
});

test("changing the account default empties every cached case choice, so the next read asks the server", async () => {
  clearResourceCache();
  let on = false;
  let asked = 0;
  server.use(
    http.get("/v1/cases/:caseId/focus-choice", () => ((asked += 1), json(answer({ account_default: on, on })))),
    http.put("/v1/me/focus-default", () => ((on = true), json({ available: true, enabled: true }))),
  );
  const first = renderUi(<Probe caseId={CASE} />);
  expect(await screen.findByText("off")).toBeInTheDocument();
  first.unmount();
  await unwrap(api.PUT("/v1/me/focus-default", { body: { enabled: true } }));
  renderUi(<Probe caseId={CASE} />);
  expect(await screen.findByText("on")).toBeInTheDocument();
  expect(asked).toBe(2);
});
