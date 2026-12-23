// What the expert sees where a fact is cited (N-015). The opinion is kept with `[[cite:n]]` markers, which the
// server checks against verified facts (rule 2); the box shows "(page 31)" instead. Each shown citation carries
// its number in characters that cannot be seen, so it stays tied to its own fact wherever it is moved, and words
// the expert types by hand can never become a citation.
export const MARKER = /\[\[cite:(\d+)\]\]/g;
const ZERO = "\u2062";
const ONE = "\u2063";
const BITS = 10; // enough for the server's 500 citations; a fixed width keeps the caret still when renumbering
const TAGGED = new RegExp(`[^\u2062\u2063][\u2062\u2063]{${BITS}}`, "g");
const UNSEEN = /[\u2062\u2063]/g;

/** The words shown for citation n, or undefined if there is no such citation. */
export type Label = (n: number) => string | undefined;

const tag = (n: number) => [...n.toString(2).padStart(BITS, "0")].map((b) => (b === "1" ? ONE : ZERO)).join("");
const numberIn = (t: string) => parseInt([...t].map((c) => (c === ONE ? "1" : "0")).join(""), 2);
const shown = (label: string, n: number) => label.slice(0, 1) + tag(n) + label.slice(1);

/** The stored text as the box shows it. */
export function toShown(body: string, label: Label): string {
  return body.replace(MARKER, (marker, n: string) => {
    const said = label(Number(n));
    return said === undefined ? marker : shown(said, Number(n));
  });
}

/** What is in the box as it is stored. A citation that has been typed into or partly deleted goes as a whole:
 * what is left of its own words is taken out, so no stray "(page 31" looks like a citation that is not one. */
export function toStored(text: string, label: Label): string {
  let out = "";
  let at = 0;
  for (const found of text.matchAll(TAGGED)) {
    const start = found.index;
    if (start < at) continue;
    const n = numberIn(found[0].slice(1));
    const said = label(n);
    if (said === undefined) continue;
    const whole = shown(said, n);
    let same = 0;
    while (same < whole.length && text[start + same] === whole[same]) same += 1;
    out += text.slice(at, start) + (same === whole.length ? `[[cite:${n}]]` : "");
    at = start + same;
  }
  return (out + text.slice(at)).replace(UNSEEN, "");
}

/** The stored text to read, not to edit: the same words with nothing hidden in them. */
export function readable(body: string, label: Label): string {
  return body.replace(MARKER, (marker, n: string) => label(Number(n)) ?? marker);
}
