import { expect, test } from "vitest";
import { carryOnPath, hasScreen, registerScreen, resetScreens, screenPath } from "./screens";

test("resetScreens forgets every registered screen", () => {
  registerScreen("x", () => "/x");
  expect(screenPath("x")).toBe("/x");
  resetScreens();
  expect(hasScreen("x")).toBe(false);
  expect(screenPath("x")).toBeNull();
});

test("the carry-on target opens the first of its screens that is inside the case", () => {
  registerScreen("new_case", () => "/cases/new");
  registerScreen("case_details", ({ caseId }) => `/cases/${caseId}/details`);
  expect(carryOnPath({ step: "prepare", screens: ["new_case", "case_details"] }, "c1")).toBe("/cases/c1/details");
  expect(carryOnPath({ step: "court", screens: [] }, "c1")).toBeNull();
  expect(carryOnPath(null, "c1")).toBeNull();
});
