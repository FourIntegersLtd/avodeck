// The reading order while the bundle is still being processed (ADR 0050): pages not sorted yet sit in "Unsorted".
import { screen, within } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { launchPack } from "../../test/fixtures";
import { axeViolations, renderAt } from "../../test/render";
import { CASE_ID } from "./testData";
import { mockReader } from "./testing";
import "./index";

describe("pages not sorted yet", () => {
  test("they are listed as Unsorted, each one a way into the page", async () => {
    mockReader(launchPack, {
      flags: { focus_filter: true },
      readingState: {
        enabled: true, total: 3, processed: 1, pages_with_facts: 0, complete: true,
        pages: [
          { page_no: 1, state: "checked", checked_by_you: false },
          { page_no: 2, state: "cut", checked_by_you: false },
          { page_no: 3, state: "failed", checked_by_you: false },
        ],
      },
    });
    const { container } = renderAt(`/cases/${CASE_ID}/read/reading-order`);
    const pile = await screen.findByRole("region", { name: "Unsorted" });
    expect(within(pile).getAllByRole("link").map((a) => a.textContent)).toEqual(["Page 2", "Page 3"]);
    expect(await axeViolations(container)).toEqual([]);
  });
});
