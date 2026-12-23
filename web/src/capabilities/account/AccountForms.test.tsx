// A-01 and A-18: the two forms that open inside "Signing in" close on Escape, and their two
// buttons sit side by side with a gap.
import { screen } from "@testing-library/react";
import { expect, test } from "vitest";
import { json, http, server, signedIn } from "../../test/api";
import { device, me } from "../../test/fixtures";
import { renderAt } from "../../test/render";

function account() {
  signedIn({ me: me({ email: "j.morgan@example.test" }) });
  server.use(http.get("/v1/me/sessions", () => json([device()])));
}

test.each([
  ["Change email", "Send the links"],
  ["Change password", "Send the link"],
])("%s: buttons are in one spaced row and Escape closes the form", async (open, send) => {
  account();
  const { user } = renderAt("/account");
  await user.click(await screen.findByRole("button", { name: open }));
  const row = screen.getByRole("button", { name: send }).parentElement;
  expect(row).toHaveClass("av-row");
  expect(row).toContainElement(screen.getByRole("button", { name: "Cancel" }));
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("button", { name: send })).toBeNull();
  expect(screen.getByRole("button", { name: open })).toHaveFocus();
});
