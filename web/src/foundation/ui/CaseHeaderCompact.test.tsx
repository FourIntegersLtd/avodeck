import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, test, vi } from "vitest";
import { registerScreen, resetScreens } from "../lib/screens";
import { renderUi } from "../../test/render";
import { CaseHeader } from ".";

afterEach(() => {
  resetScreens();
  vi.unstubAllGlobals();
});

const STEPS = [
  { key: "prepare", screens: ["conflicts"] },
  { key: "read", screens: ["reader", "couldnt_read"] },
];

function windowIs(narrow: boolean) {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: narrow && query.includes("max-width"), media: query, addEventListener: () => {}, removeEventListener: () => {} }));
}

function show(screenKey: string) {
  for (const key of ["conflicts", "reader", "couldnt_read"]) registerScreen(key, ({ caseId }) => `/cases/${caseId}/${key}`);
  renderUi(
    <MemoryRouter>
      <CaseHeader bar caseId="c1" steps={STEPS} current="read" screen={screenKey} title={<h1>Case A</h1>} subtitle="Due 30 Nov" />
    </MemoryRouter>,
  );
}

const steps = () => screen.queryByRole("navigation", { name: "Steps for this case" });
const tabs = () => screen.queryByRole("navigation", { name: "Screens in this step" });

describe.each([
  ["inside the reader", "reader", false],
  ["on a narrow window", "couldnt_read", true],
])("%s the case header is one line", (_where, screenKey, narrow) => {
  test("the case name and one Steps button; steps and tabs show on request and Escape puts them away", async () => {
    windowIs(narrow);
    const user = userEvent.setup();
    show(screenKey);
    expect(screen.getByRole("heading", { name: "Case A" })).toBeInTheDocument();
    expect(screen.queryByText("Due 30 Nov")).toBeNull();
    expect(steps()).toBeNull();
    expect(tabs()).toBeNull();
    const button = screen.getByRole("button", { name: "Steps" });
    expect(button).toHaveAttribute("aria-expanded", "false");
    await user.click(button);
    expect(button).toHaveAttribute("aria-expanded", "true");
    expect(steps()).toBeInTheDocument();
    expect(tabs()).toBeInTheDocument();
    await user.keyboard("{Escape}");
    expect(steps()).toBeNull();
    expect(button).toHaveFocus();
  });
});

test("on a wide window outside the reader the steps and tabs are always on the page", () => {
  windowIs(false);
  show("couldnt_read");
  expect(steps()).toBeInTheDocument();
  expect(tabs()).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Steps" })).toBeNull();
});

test("the Steps button also lists the screens kept at hand from every step, with a name for the row that is true", async () => {
  windowIs(false);
  for (const key of ["issues", "reader", "couldnt_read"]) registerScreen(key, ({ caseId }) => `/cases/${caseId}/${key}`);
  renderUi(
    <MemoryRouter>
      <CaseHeader bar caseId="c1" steps={STEPS} current="read" screen="reader" title={<h1>Case A</h1>} always={["issues"]} />
    </MemoryRouter>,
  );
  await userEvent.setup().click(screen.getByRole("button", { name: "Steps" }));
  expect(tabs()).toBeNull();
  const row = screen.getByRole("navigation", { name: "Screens for this case" });
  const names = within(row).getAllByRole("link").map((a) => a.textContent);
  expect(names).toEqual(["Reading", "Pages we couldn't read", "Issues and the dates you will read in full"]);
});
