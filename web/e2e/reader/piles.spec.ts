// Screen 9c, the reading order (decision 0048), in a real browser: axe, 52px buttons and 17px text, on a wide window
// and a phone, for the two lists (a page not read, one read, one to read again) and for the spot check with words waiting.
import { expect, test } from "@playwright/test";
import { CASE_A, PACKS, checkScreen, stubReader } from "./helpers";

const C = `**/v1/cases/${CASE_A}`;
const TERM = "11111111-1111-4111-8111-111111111111";
const id = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
// Before its page is read an entry is only where it is (seventh review C.1); the rest comes after the read.
const entry = (n: number, over: Record<string, unknown> = {}) => ({ id: id(n), first_page: n, section_position: n, list: "other", sort_order: 3, read: false, ...over });
const said = { read: true, kind: "consultation", event_date: "2024-02-19", date_basis: "please_check", matched: [], raises: [], obligations: [], issues: [], grades: [], processing_state: null };
const LISTS = {
  to_read: [
    entry(1, { list: "to_read", sort_order: 1 }),
    entry(2, { ...said, list: "to_read", sort_order: 1, read_again: true, obligations: [{ origin: "core", label_key: "period", label: null }] }),
  ],
  other: [
    entry(3, { ...said, matched: [{ term_id: TERM, term: "tiredness", page_no: 3, word_ids: ["w1"] }], raises: [{ route: "ai_read", reason_key: "symptom", label: "Symptom", mention: "negated", term_id: null, term: null, word_ids: [] }, { route: "words", reason_key: null, label: null, mention: null, term_id: TERM, term: "tiredness", word_ids: ["w1"] }] }),
    entry(4),
  ],
};
const order = (list: keyof typeof LISTS) => ({ status: "ready", focus_version: 1, counts: { to_read: 2, other: 199 }, next_cursor: list === "other" ? 500 : null, unticked_for_you: 12, checking: true, entries: LISTS[list] });
const SEARCHES = {
  focus_version: 2,
  searches: [["words", "ran"], ["codes", "off"], ["meaning", "partial"], ["rules", "failed"], ["ai_read", "not_finished"]].map(([route, status]) => ({ route, status })),
};
// What the check's words would confirm with them: something of each kind waits, so all of its notice is laid out.
const FOCUS = {
  fingerprint: "a".repeat(64), pending_changes: true, packs_updated: false, unticked_for_you: 12, version: 1, reading: false, ai_terms_available: false,
  period: { start: "2019-01-01", end: "2024-12-31" }, index_date: "2024-02-19",
  issues: [{ id: id(90), number: 1, text_verbatim: "Whether the tiredness was looked into", confirmed_text: null, status: "confirmed", terms: [{ id: TERM, term: "tiredness", ticked: true }] }],
};
const SPOT = {
  drawn: true, answered: true, focus_version: 1, sample_size: 100, intended_size: 100, drawn_size: 100, answered_count: 100, waiting_words: ["pallor", "breathless"], next_cursor: 20,
  entries: Array.from({ length: 3 }, (_, i) => ({ id: id(i + 50), kind: i === 1 ? null : "note", event_date: null, first_page: i + 50, last_page: i + 50, answer: i ? null : "relevant", read: i !== 1 })),
};

for (const { name, pack } of PACKS) {
  for (const width of [1440, 390]) {
    test(`09c the reading order and the spot check pass the checks at ${width} wide under the ${name}`, async ({ page }, info) => {
      await page.setViewportSize({ width, height: 900 });
      await stubReader(page, pack, {}, ["focus.spot_check"]);
      const reply = (body: unknown) => (route: import("@playwright/test").Route) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
      await page.route(`${C}/focus-choice`, reply({ available: true, case_choice: true, account_default: false, on: true, set_by: null, set_at: null }));
      await page.route(`${C}/entries?**`, (route) => reply(order(new URL(route.request().url()).searchParams.get("list") === "other" ? "other" : "to_read"))(route));
      await page.route(`${C}/focus/searches`, reply(SEARCHES));
      await page.route(`${C}/focus`, reply(FOCUS));
      await page.route(`${C}/focus/spot-check?**`, reply(SPOT));
      for (const pile of ["to_read", "other", "check"]) {
        await page.goto(`/cases/${CASE_A}/read/reading-order?group=${pile}`);
        const groups = page.getByRole("navigation", { name: "Groups of entries" });
        await expect(groups.getByRole("link", { name: "To read 2" })).toBeVisible();
        await expect(groups.getByRole("link", { name: "Other pages 199" })).toBeVisible();
        await expect(page.getByText("We're still checking the pages")).toBeVisible();
        if (pile === "to_read") await expect(page.getByText("Please read this page again")).toBeVisible();
        await expect(page.getByText("Search by meaning: This search ran on part of the records")).toBeVisible();
        await expect(page.getByRole("status").filter({ hasText: "We unticked 12 words" }).getByRole("link", { name: "Check your issues" })).toBeVisible();
        const colour = (text: string) => page.getByText(text, { exact: true }).first().evaluate((el) => getComputedStyle(el).color);
        if (pile !== "check") expect(await colour("Not read yet")).toBe("rgb(22, 32, 27)"); // ink, never the green of what is done nor a faded grey
        if (pile === "other") expect(await colour("You've read this")).toBe("rgb(30, 107, 78)");
        if (pile === "check") {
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
