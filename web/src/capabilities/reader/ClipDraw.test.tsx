// The clip tool (decision 0040): a box drawn over the page, in fractions of the page as shown, so the same
// drag gives the same clip at any zoom or turn. The server cuts the picture; this only says where.
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { ClipDraw } from "./ClipDraw";
import { withPointerEvents } from "./testing";
import "./index";

type Box = { left: number; top: number; width: number; height: number };
const at = (box: Box) =>
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(() => ({ ...box, right: box.left + box.width, bottom: box.top + box.height, x: box.left, y: box.top, toJSON: () => ({}) }));

const PAGE: Box = { left: 100, top: 50, width: 1000, height: 2000 };

function setup(box: Box = PAGE) {
  at(box);
  const onSave = vi.fn().mockResolvedValue(undefined);
  const onDone = vi.fn();
  render(<ClipDraw onSave={onSave} onDone={onDone} />);
  return { onSave, onDone, surface: screen.getByTestId("clip-surface") };
}

const press = (el: Element, x: number, y: number) => fireEvent.pointerDown(el, { clientX: x, clientY: y, button: 0, pointerId: 1 });
const move = (el: Element, x: number, y: number) => fireEvent.pointerMove(el, { clientX: x, clientY: y, pointerId: 1 });
const release = (el: Element, x: number, y: number) => fireEvent.pointerUp(el, { clientX: x, clientY: y, pointerId: 1 });
function drag(el: Element, from: [number, number], to: [number, number]) {
  press(el, ...from);
  move(el, ...to);
  release(el, ...to);
}

beforeEach(withPointerEvents);
afterEach(() => vi.restoreAllMocks());

describe("drawing a clip", () => {
  test("dragging draws a box, and Save clip sends it as fractions of the page", async () => {
    const { onSave, surface } = setup();
    drag(surface, [200, 250], [600, 1250]);
    expect(screen.getByTestId("clip-box")).toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole("button", { name: "Save clip" }));
    expect(onSave).toHaveBeenCalledWith({ x0: 0.1, y0: 0.1, x1: 0.5, y1: 0.6 }, "");
  });

  test("a drag in any direction gives the same box", async () => {
    const { onSave, surface } = setup();
    drag(surface, [600, 1250], [200, 250]);
    await userEvent.setup().click(screen.getByRole("button", { name: "Save clip" }));
    expect(onSave).toHaveBeenCalledWith({ x0: 0.1, y0: 0.1, x1: 0.5, y1: 0.6 }, "");
  });

  test("clicking one corner and then the opposite corner draws the same box", async () => {
    const { onSave, surface } = setup();
    press(surface, 200, 250);
    release(surface, 200, 250);
    press(surface, 600, 1250);
    release(surface, 600, 1250);
    await userEvent.setup().click(screen.getByRole("button", { name: "Save clip" }));
    expect(onSave).toHaveBeenCalledWith({ x0: 0.1, y0: 0.1, x1: 0.5, y1: 0.6 }, "");
  });

  test("zoomed in and scrolled, the same part of the page gives the same fractions", async () => {
    // The page is drawn twice as big and its top-left corner is scrolled out of sight.
    const { onSave, surface } = setup({ left: -300, top: -100, width: 2000, height: 4000 });
    drag(surface, [100, 300], [700, 2300]);
    await userEvent.setup().click(screen.getByRole("button", { name: "Save clip" }));
    expect(onSave).toHaveBeenCalledWith({ x0: 0.2, y0: 0.1, x1: 0.5, y1: 0.6 }, "");
  });

  test("a drag past the edge of the page stops at the edge", async () => {
    const { onSave, surface } = setup();
    drag(surface, [200, 250], [5000, 9000]);
    await userEvent.setup().click(screen.getByRole("button", { name: "Save clip" }));
    expect(onSave).toHaveBeenCalledWith({ x0: 0.1, y0: 0.1, x1: 1, y1: 1 }, "");
  });

  test("Save clip waits until there is a box", () => {
    setup();
    expect(screen.getByRole("button", { name: "Save clip" })).toBeDisabled();
  });

  test("the name is optional and is sent as typed", async () => {
    const { onSave, surface } = setup();
    const user = userEvent.setup();
    drag(surface, [200, 250], [600, 1250]);
    await user.type(screen.getByRole("textbox", { name: "Name (optional)" }), "Blood test");
    await user.click(screen.getByRole("button", { name: "Save clip" }));
    expect(onSave).toHaveBeenCalledWith({ x0: 0.1, y0: 0.1, x1: 0.5, y1: 0.6 }, "Blood test");
  });

  test("after saving it says so, clears the box and stays ready for another", async () => {
    const { surface } = setup();
    drag(surface, [200, 250], [600, 1250]);
    await userEvent.setup().click(screen.getByRole("button", { name: "Save clip" }));
    await waitFor(() => expect(screen.getByText("Clip saved. Draw another, or press Clip to stop.")).toBeInTheDocument());
    expect(screen.queryByTestId("clip-box")).not.toBeInTheDocument();
    expect(screen.getByTestId("clip-surface")).toBeInTheDocument();
  });

  test("when saving fails it says so and keeps the box", async () => {
    at(PAGE);
    const onSave = vi.fn().mockRejectedValue(new Error("no"));
    render(<ClipDraw onSave={onSave} onDone={vi.fn()} />);
    drag(screen.getByTestId("clip-surface"), [200, 250], [600, 1250]);
    await userEvent.setup().click(screen.getByRole("button", { name: "Save clip" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.getByTestId("clip-box")).toBeInTheDocument();
  });
});

describe("changing the box", () => {
  test("arrow keys move it a little, and Shift with an arrow resizes it", async () => {
    const { onSave, surface } = setup();
    drag(surface, [200, 250], [600, 1250]);
    fireEvent.keyDown(surface, { key: "ArrowRight" });
    fireEvent.keyDown(surface, { key: "ArrowDown", shiftKey: true });
    await userEvent.setup().click(screen.getByRole("button", { name: "Save clip" }));
    const [box] = onSave.mock.calls[0] as [Record<string, number>];
    expect(box.x0).toBeCloseTo(0.105, 6);
    expect(box.x1).toBeCloseTo(0.505, 6);
    expect(box.y0).toBeCloseTo(0.1, 6);
    expect(box.y1).toBeCloseTo(0.605, 6);
  });

  test("an arrow key does not go on to turn the page", () => {
    const { surface } = setup();
    drag(surface, [200, 250], [600, 1250]);
    const outside = vi.fn();
    document.addEventListener("keydown", outside);
    fireEvent.keyDown(surface, { key: "ArrowRight" });
    document.removeEventListener("keydown", outside);
    expect(outside).not.toHaveBeenCalled();
  });

  test("dragging a corner handle resizes the box", async () => {
    const { onSave, surface } = setup();
    drag(surface, [200, 250], [600, 1250]);
    const corner = document.querySelector('[data-handle="se"]') as Element;
    press(corner, 600, 1250);
    move(surface, 1000, 1850);
    release(surface, 1000, 1850);
    await userEvent.setup().click(screen.getByRole("button", { name: "Save clip" }));
    expect(onSave).toHaveBeenCalledWith({ x0: 0.1, y0: 0.1, x1: 0.9, y1: 0.9 }, "");
  });

  test("there are eight handles", () => {
    const { surface } = setup();
    drag(surface, [200, 250], [600, 1250]);
    expect(document.querySelectorAll("[data-handle]")).toHaveLength(8);
  });

  test("a handle will not squeeze the box below the least size", async () => {
    const { onSave, surface } = setup();
    drag(surface, [200, 250], [600, 1250]);
    const edge = document.querySelector('[data-handle="e"]') as Element;
    press(edge, 600, 750);
    move(surface, 150, 750);
    release(surface, 150, 750);
    await userEvent.setup().click(screen.getByRole("button", { name: "Save clip" }));
    const [box] = onSave.mock.calls[0] as [Record<string, number>];
    expect(box.x1! - box.x0!).toBeCloseTo(0.02, 6);
  });

  test("Escape throws the box away, and Escape again leaves the tool", () => {
    const { onSave, onDone, surface } = setup();
    drag(surface, [200, 250], [600, 1250]);
    fireEvent.keyDown(surface, { key: "Escape" });
    expect(screen.queryByTestId("clip-box")).not.toBeInTheDocument();
    expect(onDone).not.toHaveBeenCalled();
    fireEvent.keyDown(surface, { key: "Escape" });
    expect(onDone).toHaveBeenCalledOnce();
    expect(onSave).not.toHaveBeenCalled();
  });

  test("Enter gives a starter box to people who draw with the keyboard", async () => {
    const { onSave, surface } = setup();
    fireEvent.keyDown(surface, { key: "Enter" });
    expect(screen.getByTestId("clip-box")).toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole("button", { name: "Save clip" }));
    expect(onSave).toHaveBeenCalledOnce();
  });

  test("Cancel clears the box, and with no box it leaves the tool", async () => {
    const { onDone, surface } = setup();
    const user = userEvent.setup();
    drag(surface, [200, 250], [600, 1250]);
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByTestId("clip-box")).not.toBeInTheDocument();
    expect(onDone).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onDone).toHaveBeenCalledOnce();
  });
});
