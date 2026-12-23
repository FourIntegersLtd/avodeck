// Words for the series bars on screen 11, registered under `understand.`. A bar's own label is copied from the
// record and arrives from the API; nothing here names a medicine, a lane or a kind (rule 11).
import { registerMessages, t } from "../../foundation/i18n";

const WORDS = {
  "series.issues_one": "{{count}} issue from {{first}} to {{last}}",
  "series.issues_other": "{{count}} issues from {{first}} to {{last}}",
  "series.day_one": "{{count}} entry on {{date}}",
  "series.day_other": "{{count}} entries on {{date}}",
};

registerMessages(Object.fromEntries(Object.entries(WORDS).map(([key, value]) => [`understand.${key}`, value])));

/** A word from this file (`understand.` keys are registered above, not in the base language file). */
const word = (key: keyof typeof WORDS extends `${infer B}_${"one" | "other"}` ? B : never, params: Record<string, string | number>) => t(`understand.${key}`, params);

export function seriesIssues(count: number, first: string, last: string): string {
  return first === last ? word("series.day", { count, date: first }) : word("series.issues", { count, first, last });
}
