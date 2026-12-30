// The shell around every screen: an address that leads nowhere keeps the menu, and each tab has its own name.
import { screen, waitFor, within } from "@testing-library/react";
import { expect, test } from "vitest";
import { registerScreen } from "../foundation/lib/screens";
import { apiError, http, server, signedIn } from "../test/api";
import { CASE_A } from "../test/fixtures";
import { renderAt } from "../test/render";

test("a made-up address keeps the menu and Help", async () => {
  registerScreen("cases", () => "/cases");
  registerScreen("help", () => "/help");
  signedIn();
  renderAt("/nothing-here");
  const nav = (await screen.findAllByRole("navigation", { name: "Main" }))[0]!;
  expect(within(nav).getByRole("link", { name: "Cases" })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Help" })).toBeInTheDocument();
});

test("a case that cannot be found keeps the same menu", async () => {
  signedIn();
  server.use(
    http.get(`/v1/cases/${CASE_A}`, () => apiError(404, "not_found")),
    http.get(`/v1/cases/${CASE_A}/pack`, () => apiError(404, "not_found")),
  );
  renderAt(`/cases/${CASE_A}`);
  expect(await screen.findByText("We can't find that case.")).toBeInTheDocument();
  expect((await screen.findAllByRole("navigation", { name: "Main" })).length).toBeGreaterThan(0);
});

test("the tab is named after the screen", async () => {
  signedIn();
  const { router } = renderAt("/cases");
  await waitFor(() => expect(document.title).toBe("Cases – Avodeck"));
  await router.navigate("/help");
  await waitFor(() => expect(document.title).toBe("Help – Avodeck"));
});
