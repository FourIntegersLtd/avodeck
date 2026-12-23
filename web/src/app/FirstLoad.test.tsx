// U-030: while the app is still finding out who you are, the header is there, not a bare "Loading".
import { screen, within } from "@testing-library/react";
import { expect, test } from "vitest";
import { http, server, signedIn } from "../test/api";
import { renderAt } from "../test/render";

test("a full load shows the brand header above the loading words", async () => {
  signedIn();
  server.use(http.get("/v1/me", () => new Promise<never>(() => {})));
  renderAt("/today");
  const head = await screen.findByTestId("loading-head");
  expect(within(head).getByText("Avodeck")).toBeInTheDocument();
  expect(screen.getByRole("status")).toHaveTextContent("Loading");
});
