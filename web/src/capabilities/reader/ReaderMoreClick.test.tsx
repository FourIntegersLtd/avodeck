// Screen 09, N-006: the mouse click that opens "More" must never choose a row under the pointer.
import { fireEvent, screen, within } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import { forgetPages } from "../../foundation/lib/pageImageCache";
import { launchPack } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { CASE_ID } from "./testData";
import { mockReader } from "./testing";
import { forgetView } from "./viewer";
import "./index";

beforeEach(() => {
  forgetPages();
  forgetView();
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:page"), revokeObjectURL: vi.fn() }));
});

/** jsdom has no PointerEvent: a mouse event of the pointer type carries the button Radix looks at. */
const press = (el: Element, type: "pointerdown" | "pointerup") => fireEvent(el, new MouseEvent(type, { bubbles: true, cancelable: true, button: 0 }));

async function pressMore() {
  const api = mockReader(launchPack);
  const { user } = renderAt(`/cases/${CASE_ID}/read/118`);
  const bar = await screen.findByRole("toolbar", { name: "Page view" });
  press(within(bar).getByRole("button", { name: "More" }), "pointerdown");
  const menu = await screen.findByRole("menu", { name: "More" });
  return { api, user, menu };
}

test("letting go of the click that opened More over 'Upside down' turns nothing and leaves the menu open", async () => {
  const { api, menu } = await pressMore();
  press(within(menu).getByRole("menuitem", { name: "Upside down" }), "pointerup");
  expect(screen.getByRole("menu", { name: "More" })).toBeInTheDocument();
  expect(api.turns).toHaveLength(0);
});

test("the next click on 'Upside down' does turn the page", async () => {
  const { api, user, menu } = await pressMore();
  press(within(menu).getByRole("menuitem", { name: "Upside down" }), "pointerup");
  await user.click(within(menu).getByRole("menuitem", { name: "Upside down" }));
  await vi.waitFor(() => expect(api.turns.map((t) => t.body)).toEqual([{ degrees: 180 }]));
});
