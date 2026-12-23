// "Whole page" shows the whole page as large as the window allows (A-09), also where the screen is stacked,
// and also after zooming out (the space for the page must not shrink with the page).
import { expect, test } from "@playwright/test";
import { CASE_A, PACKS, stubReader } from "./helpers";

for (const size of [{ width: 890, height: 700 }, { width: 390, height: 800 }]) {
  for (const { name, pack } of PACKS) {
    test(`09 Whole page fills a ${size.width} x ${size.height} window under the ${name}`, async ({ page }) => {
      await page.setViewportSize(size);
      await stubReader(page, pack);
      await page.goto(`/cases/${CASE_A}/read/118`);
      await expect(page.getByRole("img", { name: "Page 118" })).toBeVisible();
      const zoomOut = page.getByRole("button", { name: "Zoom out" });
      for (let i = 0; i < 10 && (await zoomOut.isEnabled()); i++) await zoomOut.click();
      await page.getByRole("button", { name: "More" }).click();
      await page.getByRole("menuitemcheckbox", { name: "Whole page" }).click();
      const space = page.locator(".rd-viewer > .rd-paper").first();
      const sheet = page.getByTestId("page-turn");
      // As large as the window allows: most of its height, or (a narrow window) the whole width of the space.
      await expect
        .poll(async () => {
          const s = (await space.boundingBox())!;
          const p = (await sheet.boundingBox())!;
          return p.height >= size.height * 0.65 || p.width >= s.width - 2;
        })
        .toBe(true);
      // And all of it is there: inside its space, and no taller than the window.
      const s = (await space.boundingBox())!;
      const p = (await sheet.boundingBox())!;
      expect(p.height).toBeLessThanOrEqual(Math.min(s.height, size.height) + 1);
      expect(p.width).toBeLessThanOrEqual(s.width + 1);
    });
  }
}
