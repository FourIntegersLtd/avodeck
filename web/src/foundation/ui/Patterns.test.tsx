// U-079, U-044, U-042: one "pick one" look, one bottom bar, destructive buttons outlined in red, and a form's
// legend never sits beside its first choice.
import { render, screen } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "vitest";
import { BottomBar, Button, SegmentedControl } from ".";

const styles = readFileSync(join(__dirname, "styles.css"), "utf8");

test("the chosen option is the same outlined pill with a tick as everywhere else", () => {
  render(<SegmentedControl label="Show" value="a" onChange={() => undefined} options={[{ value: "a", label: "First" }, { value: "b", label: "Second" }]} />);
  const chosen = screen.getByRole("button", { name: "First" });
  const other = screen.getByRole("button", { name: "Second" });
  expect(chosen).toHaveClass("av-pill", "av-pill--selected");
  expect(chosen.querySelector("svg")).not.toBeNull();
  expect(other).toHaveClass("av-pill");
  expect(other).not.toHaveClass("av-pill--selected");
  expect(other.querySelector("svg")).toBeNull();
});

test("the bottom bar holds the main button and stays at the bottom of the screen", () => {
  render(
    <BottomBar>
      <Button>Save</Button>
    </BottomBar>,
  );
  expect(screen.getByRole("button", { name: "Save" }).parentElement).toHaveClass("av-bottom-bar");
  expect(styles).toMatch(/\.av-bottom-bar, \.av-setup-footer \{[^}]*position:\s*sticky;[^}]*bottom:\s*0/);
});

test("a button that removes something has a red outline before anyone points at it", () => {
  expect(styles).toMatch(/\.av-button--danger \{[^}]*border-color:\s*var\(--red\)/);
});

test("nothing but the buttons beside a legend floats next to it", () => {
  expect(styles).toMatch(/\.av-choices legend ~ :not\(\.av-row\) \{[^}]*clear:\s*both/);
});

test("the link inside the sign-in note is as tall as any button", () => {
  const rule = /\.av-sign-in__note \.av-button--quiet \{([^}]*)\}/.exec(styles)?.[1] ?? "";
  expect(rule).toMatch(/min-height:\s*var\(--button-min-height\)/);
});
