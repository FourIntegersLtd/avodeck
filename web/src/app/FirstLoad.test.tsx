// U-030: while the app is still finding out who you are, the header is there, not a bare "Loading".
import { screen, within } from "@testing-library/react";
import { expect, test } from "vitest";
import { http, server, signedIn } from "../test/api";
import { renderAt } from "../test/render";

test("a full load shows the brand header above the loading words", async () => {
  signedIn();
  server.use(http.get("/v1/me", () => new Promise<never>(() => {})));
  renderAt("/today");
  // Deliberately not the banner landmark: with that role, every test (and screen reader) that waits for the
  // app's banner would take this passing one instead (R5-03).
  const head = await screen.findByTestId("loading-head");
  expect(within(head).getByText("Avodeck")).toBeInTheDocument();
  expect(screen.getByRole("status")).toHaveTextContent("Loading");
});

test("the loading page has no heading: anything waiting for the screen's heading waits for the screen", async () => {
  signedIn();
  server.use(http.get("/v1/me", () => new Promise<never>(() => {})));
  renderAt("/today");
  await screen.findByTestId("loading-head");
  expect(screen.queryByRole("heading")).toBeNull();
  expect(screen.getByRole("status")).toHaveTextContent("Loading");
});
