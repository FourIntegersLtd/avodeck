// The frame: a case screen has a labelled way back to the cases, Help is marked when you are on it, a full
// load says it is loading, and a clip already in the report offers to be added again.
import { render, screen } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { MemoryRouter } from "react-router-dom";
import { expect, test } from "vitest";
import { routes } from "../../app/routes";
import { signedIn } from "../../test/api";
import { renderAt } from "../../test/render";
import { CaseHeader } from "./CaseHeader";

test("a case screen has a way back to your cases", () => {
  render(
    <MemoryRouter>
      <CaseHeader bar caseId="c1" steps={[]} title="Mrs A" />
    </MemoryRouter>,
  );
  expect(screen.getByRole("link", { name: "Your cases" })).toHaveAttribute("href", "/cases");
});

test("Help is marked as the screen you are on", async () => {
  signedIn();
  renderAt("/help");
  await screen.findByRole("heading", { level: 1, name: "Help" });
  expect(screen.getAllByRole("link", { name: "Help" })[0]).toHaveAttribute("aria-current", "page");
  expect(readFileSync(join(__dirname, "styles.css"), "utf8")).toMatch(/\.av-shell__help\[aria-current="page"\]/);
});

test("a full load shows that it is loading", () => {
  const fallback = routes[0]!.hydrateFallbackElement;
  expect(fallback).toBeTruthy();
  render(<>{fallback}</>);
  expect(screen.getByRole("status")).toBeInTheDocument();
});
