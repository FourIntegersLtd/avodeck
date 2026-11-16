// A screen asks whether a feature flag is on for the signed-in person (decision 0039: the focused-review work
// ships off). The answer comes from FastAPI (`GET /v1/feature-flags`); nothing is decided in the browser.
import { screen } from "@testing-library/react";
import { expect, test } from "vitest";
import { apiError, http, json, server } from "../../test/api";
import { renderUi } from "../../test/render";
import { clearResourceCache } from "./resourceCache";
import { useFlag } from "./flags";

function Probe({ flag }: { flag: string }) {
  return <p data-testid="out">{useFlag(flag) ? "on" : "off"}</p>;
}

const out = () => screen.getByTestId("out").textContent;

test("a flag the server says is on reads as on, and one it does not name reads as off", async () => {
  clearResourceCache();
  server.use(http.get("/v1/feature-flags", () => json({ flags: { focus_filter: true, verify_at_cite: false } })));
  renderUi(
    <>
      <Probe flag="focus_filter" />
      <Probe flag="verify_at_cite" />
      <Probe flag="no_such_flag" />
    </>,
  );
  expect((await screen.findAllByText("on")).length).toBe(1);
  expect(screen.getAllByText("off").length).toBe(2);
});

test("it is off until the answer arrives", () => {
  clearResourceCache();
  server.use(http.get("/v1/feature-flags", () => new Promise(() => {})));
  renderUi(<Probe flag="focus_filter" />);
  expect(out()).toBe("off");
});

test("it stays off when the flags cannot be loaded", async () => {
  clearResourceCache();
  server.use(http.get("/v1/feature-flags", () => apiError(500, "server_error")));
  renderUi(<Probe flag="focus_filter" />);
  await new Promise((r) => setTimeout(r, 50));
  expect(out()).toBe("off");
});
