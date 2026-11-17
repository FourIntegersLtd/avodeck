// The clip box's geometry: pure fractions of the page as shown.
import { describe, expect, test } from "vitest";
import { big, fractionAt, moved, resized, spanned, turnRect } from "./clips";

const box = { x0: 0.1, y0: 0.2, x1: 0.5, y1: 0.4 };

describe("clip geometry", () => {
  test("a pointer's place is a share of the page's drawn box, kept inside the page", () => {
    const page = { left: 100, top: 50, width: 1000, height: 2000 };
    expect(fractionAt(page, 600, 1050)).toEqual({ x: 0.5, y: 0.5 });
    expect(fractionAt(page, -10, 99999)).toEqual({ x: 0, y: 1 });
    expect(fractionAt({ left: 0, top: 0, width: 0, height: 0 }, 5, 5)).toEqual({ x: 0, y: 0 });
  });

  test("two corners make the same box in either order", () => {
    expect(spanned({ x: 0.5, y: 0.4 }, { x: 0.1, y: 0.2 })).toEqual(box);
  });

  test("a box smaller than 2% each way is too small", () => {
    expect(big(box)).toBe(true);
    expect(big({ ...box, x1: 0.11 })).toBe(false);
  });

  test("moving keeps the box's size and stays inside the page", () => {
    expect(moved(box, 2, -2)).toEqual({ x0: 0.6, y0: 0, x1: 1, y1: 0.2 });
  });

  test("resizing from an edge never leaves less than the least size", () => {
    expect(resized(box, "w", { x: 0.9, y: 0 })).toEqual({ ...box, x0: 0.48 });
    expect(resized(box, "n", { x: 0, y: 0.05 })).toEqual({ ...box, y0: 0.05 });
  });

  test.each([
    [0, box],
    [90, { x0: 0.6, y0: 0.1, x1: 0.8, y1: 0.5 }],
    [180, { x0: 0.5, y0: 0.6, x1: 0.9, y1: 0.8 }],
    [270, { x0: 0.2, y0: 0.5, x1: 0.4, y1: 0.9 }],
  ])("a box follows the page when it is turned a further %i degrees", (by, expected) => {
    const got = turnRect(box, by);
    for (const k of ["x0", "y0", "x1", "y1"] as const) expect(got[k]).toBeCloseTo(expected[k], 9);
  });

  test("turning four times in quarter turns brings the box back", () => {
    let r = box;
    for (let i = 0; i < 4; i++) r = turnRect(r, 90);
    for (const k of ["x0", "y0", "x1", "y1"] as const) expect(r[k]).toBeCloseTo(box[k], 9);
  });
});
