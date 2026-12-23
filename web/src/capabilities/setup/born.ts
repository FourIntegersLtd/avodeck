// A date of birth as three boxes, written as one text in the pack's date order (the server reads that order).
export type Part = "day" | "month" | "year";

/** The boxes in the order the pack writes dates ("DMY", "MDY", "YMD"). */
export function partsOf(order: string): Part[] {
  const names = { D: "day", M: "month", Y: "year" } as const;
  const found = [...order.toUpperCase()].flatMap((c) => (c === "D" || c === "M" || c === "Y" ? [names[c]] : []));
  return found.length === 3 ? found : ["day", "month", "year"];
}

export function splitDate(text: string, order: string): Record<Part, string> {
  const got = text.split("/");
  const out = { day: "", month: "", year: "" };
  partsOf(order).forEach((part, i) => (out[part] = got[i] ?? ""));
  return out;
}

export function joinDate(value: Record<Part, string>, order: string): string {
  const got = partsOf(order).map((part) => value[part]);
  return got.some(Boolean) ? got.join("/") : "";
}

/** A stored date (yyyy-mm-dd) as the pack writes it. */
export function writtenDate(iso: string, order: string): string {
  const [year = "", month = "", day = ""] = iso.split("-");
  return joinDate({ day, month, year }, order);
}
