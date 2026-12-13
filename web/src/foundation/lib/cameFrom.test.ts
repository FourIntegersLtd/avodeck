import { beforeEach, expect, test, vi } from "vitest";

// The module remembers what was visited, so each test loads its own copy.
beforeEach(() => vi.resetModules());
const load = () => import("./cameFrom");

test("opened directly, there is nowhere to have come from", async () => {
  const { cameFrom, notePath } = await load();
  expect(cameFrom("/support")).toBe("");
  notePath("/support");
  expect(cameFrom("/support")).toBe("");
});

test("it is the screen before this one, before and after this one is noted", async () => {
  const { cameFrom, notePath } = await load();
  notePath("/help");
  expect(cameFrom("/support")).toBe("/help");
  notePath("/support");
  expect(cameFrom("/support")).toBe("/help");
});

test.each(["/", "/sign-in"])("%s is not a screen to report on", async (path) => {
  const { cameFrom, notePath } = await load();
  notePath(path);
  notePath("/support");
  expect(cameFrom("/support")).toBe("");
});
