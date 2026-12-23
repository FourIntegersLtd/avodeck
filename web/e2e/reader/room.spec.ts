// The page gets the room: on the two common small laptop windows it shows at least 60% of the window's height.
import { expect, test } from "@playwright/test";
import { CASE_A, PACKS, stubReader } from "./helpers";

for (const size of [{ width: 967, height: 699 }, { width: 1280, height: 800 }]) {
  for (const { name, pack } of PACKS) {
    test(`09 the page has at least 60% of a ${size.width} x ${size.height} window under the ${name}`, async ({ page }) => {
      await page.setViewportSize(size);
      await stubReader(page, pack);
      await page.goto(`/cases/${CASE_A}/read/118`);
      await expect(page.getByRole("button", { name: "I've read this page" })).toBeVisible();
      await expect(page.getByRole("img", { name: "Page 118" })).toBeVisible();
      const paper = (await page.locator(".rd-viewer > .rd-paper").first().boundingBox())!;
      const shown = Math.min(paper.y + paper.height, size.height) - Math.max(paper.y, 0);
      expect(shown).toBeGreaterThanOrEqual(size.height * 0.6);
    });
  }
}
