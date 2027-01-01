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
        pages: [1, 2, 3].map((page_no) => ({ page_no, state: "extracted" as const, checked_by_you: false })),
        unsorted_pages: [2, 3],
      },
    });
    const { container } = renderAt(`/cases/${CASE_ID}/read/reading-order`);
    const pile = await screen.findByRole("region", { name: "Unsorted" });
    expect(within(pile).getAllByRole("link").map((a) => a.textContent)).toEqual(["Page 2", "Page 3"]);
    expect(await axeViolations(container)).toEqual([]);
  });

  test("a long list is shown a part at a time, as the other groups are", async () => {
    const many = Array.from({ length: 600 }, (_, i) => i + 1);
    mockReader(launchPack, {
      flags: { focus_filter: true },
      readingState: { enabled: true, total: 600, processed: 0, pages_with_facts: 0, complete: true, pages: [], unsorted_pages: many },
    });
    const { user } = renderAt(`/cases/${CASE_ID}/read/reading-order`);
    const pile = await screen.findByRole("region", { name: "Unsorted" });
    expect(within(pile).getAllByRole("link")).toHaveLength(500);
    await user.click(within(pile).getByRole("button", { name: "Show more" }));
    expect(within(pile).getAllByRole("link")).toHaveLength(600);
  });
});
