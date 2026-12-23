// One date style (U-043): a moment reads as the product's day, then the time.
import { expect, test } from "vitest";
import { formatDay, formatMoment } from "./dates";

const FILES = import.meta.glob(["../../capabilities/write/Opinion.tsx", "../../capabilities/organisations/Support*.tsx", "!**/*.test.tsx"], { query: "?raw", import: "default", eager: true }) as Record<string, string>;

test("a moment is the day in the product's style and the time on this device", () => {
  const iso = "2027-02-19T12:05:00Z";
  const time = new Date(iso).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
  expect(formatMoment(iso, "en-GB")).toBe(`${formatDay("2027-02-19", "en-GB", "medium")}, ${time}`);
  expect(formatMoment("not a date", "en-GB")).toBe("not a date");
});

test("Your opinion and the support console have no date style of their own", () => {
  expect(Object.entries(FILES).filter(([, text]) => /DateTimeFormat|toLocale(Date|Time)?String/.test(text)).map(([file]) => file)).toEqual([]);
});
