// Screen 9c, the reading order (decision 0048), in a real browser: axe, 52px buttons and 17px text, on a wide window
// and a phone, for a list with entries to read in full and for the spot check with words waiting.
import { expect, test } from "@playwright/test";
import { CASE_A, PACKS, checkScreen, stubReader } from "./helpers";

const C = `**/v1/cases/${CASE_A}`;
const TERM = "11111111-1111-4111-8111-111111111111";
const id = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const entry = (n: number, over: Record<string, unknown> = {}) => ({
  id: id(n), kind: "consultation", event_date: "2024-02-19", band: "none", first_page: n, last_page: n, read: false, matched: [], core: false, core_reason: null, routes: [], locked: true, raises: [], ...over,
});
const LIST = {
  status: "ready", focus_version: 1, counts: { match: 4, possible: 12, always: 3, unreadable: 2, none: 180, unsorted: 0 }, terms: [{ id: TERM, term: "tiredness" }], next_cursor: 500, core_total: 12, core_read: 3, unticked_for_you: 12,
  entries: [
    entry(1, { core: true, core_reason: "period", routes: ["words"], matched: [{ term_id: TERM, page_no: 1, word_ids: [] }] }),
    entry(2, { core: true, core_reason: "undated", event_date: null }),
    entry(3, { read: true, locked: false, routes: ["ai_read", "rules"], raises: [{ route: "ai_read", reason_key: "symptom", label: "Symptom", mention: "negated", term_id: null, word_ids: [] }, { route: "rules", reason_key: "test_result", label: "Test result", mention: null, term_id: null, word_ids: [] }] }),
    entry(4),
  ],
};
const SEARCHES = {
  focus_version: 2,
  moved: { earlier: 3, later: 1, core_joined: 1, core_left: 2, added: 3 },
  searches: [["words", "ran"], ["codes", "off"], ["meaning", "partial"], ["rules", "failed"], ["ai_read", "not_finished"]].map(([route, status]) => ({ route, status, considered: 0, raised: 0, not_covered: 0 })),
};
// What the check's words would confirm with them: something of each kind waits, so all of its notice is laid out.
const FOCUS = {
  fingerprint: "a".repeat(64), pending_changes: true, packs_updated: false, unticked_for_you: 12, version: 1, reading: false, ai_terms_available: false,
  period: { start: "2019-01-01", end: "2024-12-31" }, index_date: "2024-02-19",
  issues: [{ id: id(90), number: 1, text_verbatim: "Whether the tiredness was looked into", confirmed_text: null, status: "confirmed", terms: [{ id: TERM, term: "tiredness", ticked: true }] }],
};
const SPOT = {
  drawn: true, answered: true, focus_version: 1, sample_size: 100, intended_size: 100, drawn_size: 100, answered_count: 100, waiting_words: ["pallor", "breathless"], next_cursor: 20,
  entries: Array.from({ length: 3 }, (_, i) => ({ id: id(i + 50), kind: "note", event_date: null, first_page: i + 50, last_page: i + 50, answer: i ? null : "relevant", read: i !== 1 })),
};

for (const { name, pack } of PACKS) {
  for (const width of [1440, 390]) {
    test(`09c the reading order and the spot check pass the checks at ${width} wide under the ${name}`, async ({ page }, info) => {
      await page.setViewportSize({ width, height: 900 });
      await stubReader(page, pack, {}, ["focus.spot_check"]);
      const reply = (body: unknown) => (route: import("@playwright/test").Route) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
      await page.route(`${C}/focus-choice`, reply({ available: true, case_choice: true, account_default: false, on: true, set_by: null, set_at: null }));
      await page.route(`${C}/entries?**`, reply(LIST));
      await page.route(`${C}/focus/searches`, reply(SEARCHES));
      await page.route(`${C}/focus`, reply(FOCUS));
      await page.route(`${C}/focus/spot-check?**`, reply(SPOT));
      for (const pile of ["core", "match", "none"]) {
        await page.goto(`/cases/${CASE_A}/read/reading-order?group=${pile}`);
        await expect(page.getByRole("heading", { name: "Must read in full" })).toBeVisible();
        await expect(page.getByText("3 of 12 read")).toBeVisible();
        await expect(page.getByText("3 to an earlier group, 1 to a later group")).toBeVisible();
        await expect(page.getByText("Search by meaning: This search ran on part of the records")).toBeVisible();
        await expect(page.getByRole("status").filter({ hasText: "We unticked 12 words" }).getByRole("link", { name: "Check your issues" })).toBeVisible();
        const colour = (text: string) => page.getByText(text, { exact: true }).first().evaluate((el) => getComputedStyle(el).color);
        expect(await colour("Not read yet")).toBe("rgb(22, 32, 27)"); // ink, never the green of what is done nor a faded grey
        expect(await colour("You've read this")).toBe("rgb(30, 107, 78)");
        if (pile === "none") {
          await expect(page.getByText("100 of 100 answered")).toBeVisible();
          await expect(page.getByRole("list", { name: "What will be confirmed" })).toBeVisible();
          await expect(page.getByRole("button", { name: "Use these words and sort again" })).toBeVisible();
        }
        await checkScreen(page);
        expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
        await page.screenshot({ path: info.outputPath(`${pile}.png`), fullPage: true });
      }
    });
  }
}
