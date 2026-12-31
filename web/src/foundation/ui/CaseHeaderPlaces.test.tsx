// U-032: inside a case, Today, Messages and Help are still one click away.
import { screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, test } from "vitest";
import { registerScreen, resetScreens } from "../lib/screens";
import { renderUi } from "../../test/render";
import { CaseHeader } from ".";

afterEach(() => resetScreens());

test("the case bar links to Today, Messages and Help", () => {
  registerScreen("help", () => "/help");
  renderUi(
    <MemoryRouter>
      <CaseHeader bar caseId="c1" steps={[{ key: "read" }]} current="read" />
    </MemoryRouter>,
  );
  expect(screen.getByRole("link", { name: "Today" })).toHaveAttribute("href", "/today");
  expect(screen.getByRole("link", { name: "Messages" })).toHaveAttribute("href", "/messages");
  expect(screen.getByRole("link", { name: "Help" })).toHaveAttribute("href", "/help");
});
