// What both the live stream and the time heartbeat mean by "the person is away".
import { afterEach, expect, test, vi } from "vitest";
import { IDLE_LIMIT_S, isAway, onInput } from "./activity";

afterEach(() => vi.restoreAllMocks());

test("away is a hidden tab, or more than five minutes without input", () => {
  const seen = vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
  expect(IDLE_LIMIT_S).toBe(300);
  expect(isAway(Date.now() - 300_000)).toBe(false);
  expect(isAway(Date.now() - 301_000)).toBe(true);
  seen.mockReturnValue("hidden");
  expect(isAway(Date.now())).toBe(true);
});

test("input means a key, a pointer, the wheel or a touch, until listening stops", () => {
  const heard = vi.fn();
  const stop = onInput(heard);
  for (const name of ["keydown", "pointerdown", "pointermove", "wheel", "touchstart"]) document.dispatchEvent(new Event(name));
  expect(heard).toHaveBeenCalledTimes(5);
  stop();
  document.dispatchEvent(new Event("keydown"));
  expect(heard).toHaveBeenCalledTimes(5);
});
