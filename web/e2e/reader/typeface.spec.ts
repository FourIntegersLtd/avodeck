// The line above each suggestion (its status and kind) is set in the same typeface as the screen (A-10).
import { expect, test } from "@playwright/test";
import { CASE_A, PACKS, stubReader } from "./helpers";

for (const { name, pack } of PACKS) {
  test(`09 the line above each suggestion uses the screen's typeface under the ${name}`, async ({ page }) => {
    await stubReader(page, pack);
    await page.goto(`/cases/${CASE_A}/read/118`);
    await page.getByRole("button", { name: "I've read this page" }).click();
    const card = page.getByRole("article", { name: /Dr P consultation/ });
    await expect(card).toBeVisible();
    const font = (el: Element) => getComputedStyle(el).fontFamily;
    const screen = await page.locator("body").evaluate(font);
    const lines = page.locator(".rd-row__meta");
    await expect(lines.first()).toBeVisible();
    expect(await lines.evaluateAll((all) => all.map((el) => getComputedStyle(el).fontFamily))).toEqual(Array(await lines.count()).fill(screen));
  });
}
