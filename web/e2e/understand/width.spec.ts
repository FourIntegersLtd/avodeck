// The Understand screens use the whole window on a wide screen: no empty margins beside the timeline.
import { expect, test } from "@playwright/test";
import { CASE_A, PACKS, showTimelineMap, stubUnderstand } from "./helpers";

test("11 the timeline fills a wide window", async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await stubUnderstand(page, PACKS[0]!);
  await page.goto(`/cases/${CASE_A}/timeline`);
  await expect(page.getByRole("heading", { level: 2, name: "The timeline" })).toBeVisible();
  const box = (await page.locator(".av-page").first().boundingBox())!;
  expect(box.width).toBeGreaterThan(1800);
});

// N-027: at 890 wide the chart's entry panel is a sheet; nothing in it may be squeezed into the thing below.
test("11 nothing in the chart's entry panel overlaps at 890 wide", async ({ page }) => {
  await page.setViewportSize({ width: 890, height: 699 });
  await stubUnderstand(page, PACKS[0]!);
  await page.goto(`/cases/${CASE_A}/timeline`);
  await showTimelineMap(page);
  await page.locator(".av-story-card").first().click();
  const panel = page.getByRole("complementary", { name: "The entry you opened" });
  await expect(panel.getByRole("button", { name: "Back to normal" })).toBeVisible();
  const overlaps = await panel.evaluate((aside) => {
    const boxes = [...aside.querySelectorAll("a, button")].map((el) => ({ name: el.textContent || el.getAttribute("aria-label") || el.tagName, r: el.getBoundingClientRect() })).filter((b) => b.r.width > 0);
    return boxes.flatMap((a, i) => boxes.slice(i + 1).filter((b) => a.r.left < b.r.right - 1 && b.r.left < a.r.right - 1 && a.r.top < b.r.bottom - 1 && b.r.top < a.r.bottom - 1).map((b) => `${a.name} / ${b.name}`));
  });
  expect(overlaps).toEqual([]);
});

// U-038: the list shows an entry's words whole; a long entry wraps and is never cut with "…".
test("11 a long entry in the list is not cut short", async ({ page }) => {
  await page.setViewportSize({ width: 890, height: 699 });
  await stubUnderstand(page, PACKS[0]!);
  await page.goto(`/cases/${CASE_A}/timeline`);
  const quote = page.getByTestId("timeline-chronology").locator(".av-list-row__quote").first();
  await expect(quote).toBeVisible();
  const hidden = await quote.evaluate((el) => {
    el.textContent = "words ".repeat(80);
    return el.scrollWidth - el.clientWidth;
  });
  expect(hidden).toBeLessThanOrEqual(1);
});
