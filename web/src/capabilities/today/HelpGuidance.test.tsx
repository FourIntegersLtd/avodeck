// N-049: Help gives some guidance, an email address, and the terms and privacy policy.
import { screen } from "@testing-library/react";
import { expect, test } from "vitest";
import { signedIn } from "../../test/api";
import { axeViolations, renderAt } from "../../test/render";

test("Help says what to try first and how else to reach us", async () => {
  signedIn();
  const { container } = renderAt("/help");
  expect(await screen.findByRole("heading", { name: "Things to try first" })).toBeInTheDocument();
  expect(screen.getByText("Lost your phone? Use one of your backup codes when you sign in.")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Change your email, password or devices" })).toHaveAttribute("href", "/account");
  expect(screen.getByRole("link", { name: "hello@avodeck.com" })).toHaveAttribute("href", "mailto:hello@avodeck.com");
  expect(await axeViolations(container)).toEqual([]);
});

test.each(["Terms of service", "Privacy policy"])("Help can show the %s", async (name) => {
  signedIn();
  const { user } = renderAt("/help");
  const link = await screen.findByRole("button", { name });
  expect(link).toHaveAttribute("aria-expanded", "false");
  await user.click(link);
  expect(screen.getByRole("region", { name })).toHaveTextContent("hello@avodeck.com");
});
