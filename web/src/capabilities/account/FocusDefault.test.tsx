// S28 "Focus on the issues in this case": the person's own default for new cases, shown only while the staff flag is
// on for them (decision 0039, amended). A real switch; no step-up, because it is not sign, send, export, delete or
// a retention change.
import { screen, waitFor, within } from "@testing-library/react";
import { expect, test } from "vitest";
import { apiError, http, HttpResponse, json, server, signedIn } from "../../test/api";
import { device } from "../../test/fixtures";
import { axeViolations, renderAt } from "../../test/render";

function account(focus: { available: boolean; enabled: boolean }) {
  signedIn();
  server.use(
    http.get("/v1/me/sessions", () => json([device()])),
    http.get("/v1/me/focus-default", () => json(focus)),
  );
}

test("it is not on the screen while the staff flag is off for the person", async () => {
  account({ available: false, enabled: false });
  renderAt("/account");
  await screen.findByRole("region", { name: "How we tell you things" });
  expect(screen.queryByRole("region", { name: "Focus on the issues in new cases" })).not.toBeInTheDocument();
  expect(screen.queryByRole("switch")).not.toBeInTheDocument();
});

test("it shows a switch in plain words, off to begin with, that says nothing is hidden", async () => {
  account({ available: true, enabled: false });
  const { container } = renderAt("/account");
  const section = await screen.findByRole("region", { name: "Focus on the issues in new cases" });
  expect(within(section).getByText(/Nothing is hidden/)).toBeInTheDocument();
  expect(within(section).getByText(/Cases you already have keep their own setting/)).toBeInTheDocument();
  const toggle = within(section).getByRole("switch", { name: "Focus on the issues in my new cases" });
  expect(toggle).toHaveAttribute("aria-checked", "false");
  expect(await axeViolations(container)).toEqual([]);
});

test("switching it on saves the person's choice and shows it on", async () => {
  account({ available: true, enabled: false });
  let sent: unknown = null;
  server.use(
    http.put("/v1/me/focus-default", async ({ request }) => {
      sent = await request.json();
      return HttpResponse.json({ available: true, enabled: true });
    }),
  );
  const { user } = renderAt("/account");
  const toggle = await screen.findByRole("switch", { name: "Focus on the issues in my new cases" });
  await user.click(toggle);
  await waitFor(() => expect(sent).toEqual({ enabled: true }));
  expect(toggle).toHaveAttribute("aria-checked", "true");
});

test("when it cannot be saved the switch goes back and says so", async () => {
  account({ available: true, enabled: true });
  server.use(http.put("/v1/me/focus-default", () => apiError(500, "server_error")));
  const { user } = renderAt("/account");
  const toggle = await screen.findByRole("switch", { name: "Focus on the issues in my new cases" });
  expect(toggle).toHaveAttribute("aria-checked", "true");
  await user.click(toggle);
  await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
  expect(toggle).toHaveAttribute("aria-checked", "true");
});
