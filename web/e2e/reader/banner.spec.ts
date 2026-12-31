// The line saying why this page matters is read in full on narrow and short windows: it wraps, never cut off.
import { expect, test } from "@playwright/test";
import { CASE_A, PACKS, stubReader } from "./helpers";

for (const size of [{ width: 390, height: 800 }, { width: 901, height: 700 }]) {
  for (const { name, pack } of PACKS) {
    test(`09 the whole banner can be read on a ${size.width} x ${size.height} window under the ${name}`, async ({ page }) => {
      await page.setViewportSize(size);
      await stubReader(page, pack, { period_start: "2024-05-01", period_end: "2024-09-30" });
      await page.goto(`/cases/${CASE_A}/read/118`);
      await page.getByRole("button", { name: "I've read this page" }).click();
      await expect(page.getByRole("article", { name: /Dr P consultation/ })).toBeVisible();
      const line = page.locator(".rd-banner__row p");
      await expect(line).toContainText("2024");
      const cut = await line.evaluate((el) => el.scrollWidth - el.clientWidth);
      expect(cut).toBeLessThanOrEqual(0);
    });
  }
}
