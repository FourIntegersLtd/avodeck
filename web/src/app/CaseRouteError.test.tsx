// A screen that crashes inside a case keeps the header, the case bar and its steps, and offers a way back (FR-01).
import { screen, within } from "@testing-library/react";
import { matchRoutes } from "react-router-dom";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { http, json, server, signedIn } from "../test/api";
import { CASE_A, launchPack } from "../test/fixtures";
import { axeViolations, renderAt } from "../test/render";
import { capabilityCaseRoutes, capabilityRoutes } from "./capabilityRoutes";
import { routes } from "./routes";

const path = capabilityCaseRoutes.find((r) => r.path && !/[:*]/.test(r.path))!.path!;
const caseScreen = matchRoutes(routes, `/cases/${CASE_A}/${path}`)!.at(-1)!.route; // as the app mounts it
const today = capabilityRoutes.find((r) => r.path === "today")!;
const kept = { caseScreen: caseScreen.lazy, today: today.lazy };

function Crash(): never {
  throw new TypeError("Cannot read properties of undefined");
}

beforeEach(() => {
  vi.spyOn(console, "error").mockImplementation(() => undefined);
  signedIn();
  server.use(http.get("/v1/cases/:caseId", () => json({ id: CASE_A, label: "Case Zed", allowed_actions: [], stage: null })));
});

afterEach(() => {
  caseScreen.lazy = kept.caseScreen;
  today.lazy = kept.today;
  vi.restoreAllMocks();
});

test("a crash inside a case keeps the case bar and its steps, with a link to Today", async () => {
  caseScreen.lazy = (() => Promise.resolve({ Component: Crash })) as never;
  const { container } = renderAt(`/cases/${CASE_A}/${path}`);
  expect(await screen.findByRole("heading", { level: 2, name: "Something went wrong" })).toBeInTheDocument();
  expect(await screen.findByRole("heading", { level: 1, name: "Case Zed" })).toBeInTheDocument();
  expect(screen.getAllByRole("listitem").length).toBeGreaterThanOrEqual(launchPack.workflow_steps.length);
  expect(screen.getAllByRole("main")).toHaveLength(1);
  const main = within(screen.getByRole("main"));
  expect(main.getByRole("button", { name: "Reload the page" })).toBeInTheDocument();
  const back = main.getByRole("link", { name: "Go to Today" });
  expect(back).toHaveAttribute("href", "/today");
  expect(back).toHaveClass("av-button"); // the design system's button: at least 52px high
  expect(await axeViolations(container)).toEqual([]);
});

test("the link to Today leaves the error behind", async () => {
  caseScreen.lazy = (() => Promise.resolve({ Component: Crash })) as never;
  today.lazy = (() => Promise.resolve({ Component: () => <p>Today screen</p> })) as never;
  const { user } = renderAt(`/cases/${CASE_A}/${path}`);
  await user.click(await screen.findByRole("link", { name: "Go to Today" }));
  expect(await screen.findByText("Today screen")).toBeInTheDocument();
  expect(screen.queryByText("Something went wrong")).toBeNull();
});

test("a crash outside a case offers the same way back", async () => {
  today.lazy = (() => Promise.resolve({ Component: Crash })) as never;
  renderAt("/today");
  expect(await screen.findByRole("heading", { level: 1, name: "Something went wrong" })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Go to Today" })).toHaveAttribute("href", "/today");
});
