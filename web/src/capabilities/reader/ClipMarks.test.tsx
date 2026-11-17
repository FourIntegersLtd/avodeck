// The faint boxes where clips were cut (decision 0040): a clip keeps the turn it was drawn in, and its box is placed
// on the page as it is shown now, whatever the page's turn is today.
import { render, screen } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import type { Schemas } from "../../foundation/platform-client";
import { ClipMarks } from "./ClipDraw";

const made = (rotation: number): Schemas["ClipOut"] => ({
  id: "c0000000-0000-4000-8000-000000000001",
  page_no: 7,
  region: { x0: 0.1, y0: 0.2, x1: 0.6, y1: 0.4 },
  rotation: rotation as 0 | 90 | 180 | 270,
  label: "",
  width_px: 900,
  height_px: 400,
  sha256: "a".repeat(64),
  created_by: "p",
  created_at: "2026-11-17T10:00:00Z",
  removed_at: null,
});

// [drawn in, shown now, left, top, width, height] in percent, worked out by hand on a page one unit square.
const CASES: Array<[number, number, number, number, number, number]> = [
  [0, 0, 10, 20, 50, 20],
  [0, 90, 60, 10, 20, 50],
  [90, 0, 20, 40, 20, 50], // turned back a quarter: x = y0, y = 1 - x1
  [90, 90, 10, 20, 50, 20],
  [90, 180, 60, 10, 20, 50],
  [180, 0, 40, 60, 50, 20],
  [270, 90, 40, 60, 50, 20],
  [270, 180, 20, 40, 20, 50],
  [270, 0, 60, 10, 20, 50],
];

describe("clip marks", () => {
  test.each(CASES)("a clip drawn at %i degrees, with the page shown at %i, lies at %f%% %f%% (%f%% by %f%%)", (drawn, shown, left, top, width, height) => {
    render(<ClipMarks clips={[made(drawn)]} pageNo={7} turn={shown} open={null} />);
    const mark = screen.getByTestId("clip-mark");
    expect(parseFloat(mark.style.left)).toBeCloseTo(left, 6);
    expect(parseFloat(mark.style.top)).toBeCloseTo(top, 6);
    expect(parseFloat(mark.style.width)).toBeCloseTo(width, 6);
    expect(parseFloat(mark.style.height)).toBeCloseTo(height, 6);
  });
});
