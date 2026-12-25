// The page gets the room on narrow windows too (U-002, N-027): at 890 x 699 it shows at least half the
// window, and on a phone
// the reader's own bars take no more than 200px above it (the header above the reader is foundation's).
import { expect, test, type Page } from "@playwright/test";
import { CASE_A, PACKS, stubReader } from "./helpers";

async function boxes(page: Page) {
  await expect(page.getByRole("button", { name: "I've read this page" })).toBeVisible();
  await expect(page.getByRole("img", { name: "Page 118" })).toBeVisible();
  return page.evaluate(() => {
    const h = (s: string) => {
      const r = document.querySelector(s)?.getBoundingClientRect();
      return r ? [Math.round(r.y), Math.round(r.height)] : null;
    };
    return Object.fromEntries([".rd", ".rd-banner", ".rd-bar", ".rd-work", ".rd-pane", ".rd-viewer > .rd-paper", ".rd-foot"].map((s) => [s, h(s)]));
  });
}

for (const { name, pack } of PACKS) {
  test(`09 the page shows at least half of an 890 x 699 window under the ${name}`, async ({ page }) => {
    await page.setViewportSize({ width: 890, height: 699 });
    await stubReader(page, pack);
    await page.goto(`/cases/${CASE_A}/read/118`);
    const b = await boxes(page);
    console.log(JSON.stringify(b));
    const [y, height] = b[".rd-viewer > .rd-paper"]!;
    const foot = b[".rd-foot"]![0]!;
    expect(Math.min(y! + height!, foot, 699) - y!).toBeGreaterThanOrEqual(350);
  });

  test(`09 on a 390 wide phone the reader's bars take at most 200px above the page under the ${name}`, async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 699 });
    await stubReader(page, pack);
    await page.goto(`/cases/${CASE_A}/read/118`);
    const b = await boxes(page);
    console.log(JSON.stringify(b));
    expect(b[".rd-viewer > .rd-paper"]![0]! - b[".rd"]![0]!).toBeLessThanOrEqual(200);
  });
}
