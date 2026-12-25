// S02, S04, S05 and S06 in the built app (CSP in force): each shows its main content, passes axe with colour
// contrast, keeps every button at least 52px tall and body text at least 17px.
import { expect, test } from "@playwright/test";
import { CASE_A, expectAccessible, stubSetupApi } from "./helpers";

test.beforeEach(async ({ page }) => {
  await stubSetupApi(page);
});

test("S02 Your expert profile", async ({ page }) => {
  await page.goto("/profile");
  await expect(page.getByRole("heading", { level: 1, name: "Your expert profile" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Where you've practised" }).getByText("2011 – now")).toBeVisible();
  await page.getByRole("button", { name: "Match your headings to report sections" }).click();
  await expect(page.getByRole("region", { name: "Your report template" }).getByLabel("My opinion")).toBeVisible();
  await page.getByRole("button", { name: "See who you acted for in the last 12 months" }).click();
  await expect(page.getByRole("region", { name: "Who you acted for in the last 12 months" })).toBeVisible();
  await expectAccessible(page);
});

test("S04 Start a new case", async ({ page }) => {
  await page.goto("/cases/new");
  await expect(page.getByRole("heading", { level: 1, name: "Start a new case" })).toBeVisible();
  await expect(page.getByRole("radiogroup", { name: /Who is this case for\?/ })).toBeVisible();
  await expect(page.getByLabel("A short name for the case")).toBeVisible();
  await expectAccessible(page);
});

test("S04 Set up the case", async ({ page }) => {
  await page.goto(`/cases/${CASE_A}/details`);
  await expect(page.getByRole("heading", { level: 1, name: "Set up the case" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Here's what we read in the letter" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Who instructed you?" }).getByText("Ms Rees, Rees & Co")).toBeVisible();
  await expectAccessible(page);
});

test("S05 A quick check before you start", async ({ page }) => {
  await page.goto(`/cases/${CASE_A}/conflicts`);
  await expect(page.getByRole("heading", { level: 1, name: "A quick check before you start" })).toBeVisible();
  await expect(page.getByRole("region", { name: "What we'll add to your report" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Confirm and continue" })).toBeVisible();
  await expectAccessible(page);
});

test("S05 stepping back opens a dialog that passes axe", async ({ page }) => {
  await page.goto(`/cases/${CASE_A}/conflicts`);
  await page.getByRole("button", { name: "Step back from this case" }).click();
  await expect(page.getByRole("dialog", { name: "Step back from this case" })).toBeVisible();
  await expectAccessible(page);
});

test("S06 What you've been asked", async ({ page }) => {
  await page.goto(`/cases/${CASE_A}/questions`);
  await expect(page.getByRole("heading", { level: 1, name: "What you've been asked" })).toBeVisible();
  await expect(page.getByRole("article", { name: "Question 2" }).getByText("The letter says:")).toBeVisible();
  await expect(page.getByRole("button", { name: /^Draft a note to the / })).toBeVisible();
  await expect(page.getByText("1 of 3 questions and assumptions confirmed")).toBeVisible();
  await expectAccessible(page);
});

test("S06b Issues and the dates you will read in full: confirming without the dates to read in full asks for them", async ({ page }) => {
  await page.goto(`/cases/${CASE_A}/issues`);
  await expect(page.getByRole("heading", { level: 1, name: "Issues and the dates you will read in full" })).toBeVisible();
  const dates = page.getByRole("form", { name: "Must read in full" });
  await expect(dates.getByText("Every entry with no date")).toBeVisible();
  await page.getByRole("button", { name: "Confirm issues" }).click();
  await expect(dates.getByRole("alert")).toBeVisible();
  await expect(dates.getByLabel("First day")).toBeFocused();
  await expectAccessible(page);
});

// ROUGH-020: the bar of buttons stays at the bottom of a tall window, and never covers the box just opened.
for (const height of [560, 760]) {
  test(`S06b the box for an issue of your own is clear of the button bar in a window ${height}px tall`, async ({ page }) => {
    await page.setViewportSize({ width: 1280, height });
    await page.goto(`/cases/${CASE_A}/issues`);
    await page.getByRole("button", { name: "Add an issue of your own" }).click();
    const box = page.getByLabel("The issue, in your words");
    await expect(box).toBeFocused();
    await expect(box).toBeInViewport({ ratio: 1 });
    await expect(page.getByRole("button", { name: "Add this issue" })).toBeInViewport({ ratio: 1 });
    const form = (await page.getByRole("form", { name: "Add an issue of your own" }).boundingBox())!;
    const bar = (await page.locator(".av-setup-footer").boundingBox())!;
    expect(form.y + form.height).toBeLessThanOrEqual(bar.y + 1);
    await page.keyboard.type("Whether the follow-up was arranged"); // the button is off until there is something to add
    await page.getByRole("button", { name: "Add this issue" }).click({ trial: true }); // and nothing lies over it
  });
}

// The bar of buttons sticks to the bottom of a small screen too, with its buttons still 52px tall, and still never
// covers the box just opened.
for (const [width, height] of [[390, 740], [768, 900], [1280, 560]] as const) {
  test(`S06b the button bar stays at the bottom of a ${width} by ${height}px screen`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await page.goto(`/cases/${CASE_A}/issues`);
    await expect(page.getByRole("heading", { level: 1, name: "Issues and the dates you will read in full" })).toBeVisible();
    const bar = page.locator(".av-setup-footer");
    const add = page.getByRole("button", { name: "Add an issue of your own" });
    await expect(add).toBeVisible();
    await page.evaluate(() => window.scrollTo(0, 0));
    const stuck = (await bar.boundingBox())!;
    expect(Math.round(stuck.y + stuck.height)).toBeLessThanOrEqual(height);
    for (const button of await bar.getByRole("button").all()) expect((await button.boundingBox())!.height).toBeGreaterThanOrEqual(52);
    await add.click();
    const box = page.getByLabel("The issue, in your words");
    await expect(box).toBeFocused();
    await expect(box).toBeInViewport({ ratio: 1 });
    await expect(page.getByRole("button", { name: "Add this issue" })).toBeInViewport({ ratio: 1 });
    const form = (await page.getByRole("form", { name: "Add an issue of your own" }).boundingBox())!;
    expect(form.y + form.height).toBeLessThanOrEqual((await bar.boundingBox())!.y + 1);
  });
}

// WCAG 2.4.11: whatever takes the cursor when tabbing is not left wholly under the bar of buttons.
for (const [width, height] of [[1280, 560], [390, 740]] as const) {
  test(`S06b nothing focused by tabbing hides under the button bar at ${width} by ${height}px`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await page.goto(`/cases/${CASE_A}/issues`);
    await expect(page.getByRole("button", { name: "Add an issue of your own" })).toBeVisible();
    const hidden: string[] = [];
    for (let i = 0; i < 40; i++) {
      await page.keyboard.press("Tab");
      const under = await page.evaluate(() => {
        const bar = document.querySelector(".av-setup-footer")!;
        const el = document.activeElement as HTMLElement | null;
        if (!el || el === document.body || bar.contains(el)) return null;
        const box = el.getBoundingClientRect();
        return box.top >= bar.getBoundingClientRect().top - 1 ? (el.getAttribute("aria-label") ?? el.textContent ?? el.tagName) : null;
      });
      if (under !== null) hidden.push(under);
    }
    expect(hidden).toEqual([]);
  });
}
