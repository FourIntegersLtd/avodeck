// A tick in the step bar means the step is finished, never only that it comes before the current one (U-019, U-051).
import { MemoryRouter } from "react-router-dom";
import { expect, test } from "vitest";
import { renderUi } from "../../test/render";
import { CaseHeader } from "./CaseHeader";

const steps = [{ key: "prepare" }, { key: "read" }, { key: "write" }, { key: "court" }];
const ticked = (progress?: Record<string, { done: number; total: number; percent: number; finished?: boolean }>) => {
  const { container } = renderUi(
    <MemoryRouter>
      <CaseHeader bar caseId="c1" steps={steps} current="write" progress={progress} title="Mrs A" />
    </MemoryRouter>,
  );
  return [...container.querySelectorAll(".av-step")].map((s) => s.querySelector("svg.av-step__tick") !== null);
};

test("an earlier step with work left, or nothing counted, has no tick", () => {
  expect(ticked({ prepare: { done: 0, total: 4, percent: 0 }, read: { done: 3, total: 4, percent: 75 } })).toEqual([false, false, false, false]);
  expect(ticked()).toEqual([false, false, false, false]);
});

test("a finished step has a tick wherever it is, except the one on screen", () => {
  const all = { done: 4, total: 4, percent: 100 };
  expect(ticked({ prepare: all, write: all, court: all })).toEqual([true, false, false, true]);
});

test("the server says when a step is truly finished: a full count alone is not a tick (N-010)", () => {
  const full = { done: 2, total: 2, percent: 100 };
  expect(ticked({ prepare: { ...full, finished: false }, read: { ...full, finished: true } })).toEqual([false, true, false, false]);
});
