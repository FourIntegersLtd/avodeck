// What the expert sees where a fact is cited (N-015). The opinion is kept with `[[cite:n]]` markers, which the
// server checks against verified facts (rule 2); the box shows "(page 31)" instead. Each shown citation carries,
// in characters that cannot be seen, which fact it cites (not its number, which means another fact in another
// question, R2-08). It stays tied to that fact wherever it is moved or pasted, and words the expert types by hand
// can never become a citation.
export const MARKER = /\[\[cite:(\d+)\]\]/g;
const ZERO = "\u2062";
const ONE = "\u2063";
const BITS = 24; // a fixed width, so a tag is found whole
const TAGGED = new RegExp(`[^\u2062\u2063][\u2062\u2063]{${BITS}}`, "g");
const UNSEEN = /[\u2062\u2063]/g;

/** The words shown for citation n and the fact it cites, or undefined if there is no such citation. */
export type Label = (n: number) => { words: string; fact: string } | undefined;

/** A short code for the fact (FNV-1a), written in the unseen characters. */
function tag(fact: string): string {
  let hash = 0x811c9dc5;
  for (const c of fact) hash = Math.imul(hash ^ c.charCodeAt(0), 0x01000193) >>> 0;
  return [...(hash >>> (32 - BITS)).toString(2).padStart(BITS, "0")].map((b) => (b === "1" ? ONE : ZERO)).join("");
}
const shown = (words: string, code: string) => words.slice(0, 1) + code + words.slice(1);

/** Whether the box holds a citation of this fact. */
export const cites = (text: string, fact: string) => text.includes(tag(fact));

/** The stored text as the box shows it. */
export function toShown(body: string, label: Label): string {
  return body.replace(MARKER, (marker, n: string) => {
    const said = label(Number(n));
    return said === undefined ? marker : shown(said.words, tag(said.fact));
  });
}

/** What is in the box as it is stored. A citation that has been typed into or partly deleted goes as a whole:
 * what is left of its own words is taken out, so no stray "(page 31" looks like a citation that is not one. */
export function toStored(text: string, label: Label): string {
  const cited = new Map<string, { n: number; words: string }>();
  for (let n = 1, said = label(n); said; n += 1, said = label(n)) cited.set(tag(said.fact), { n, words: said.words });
  let out = "";
  let at = 0;
  for (const found of text.matchAll(TAGGED)) {
    const start = found.index;
    if (start < at) continue;
    const code = found[0].slice(1);
    const own = cited.get(code);
    if (!own) continue; // a fact that is not cited here: its words stay as words
    const whole = shown(own.words, code);
    let same = 0;
    while (same < whole.length && text[start + same] === whole[same]) same += 1;
    out += text.slice(at, start) + (same === whole.length ? `[[cite:${own.n}]]` : "");
    at = start + same;
  }
  return (out + text.slice(at)).replace(UNSEEN, "");
}

/** The stored text to read, not to edit: the same words with nothing hidden in them. */
export function readable(body: string, label: Label): string {
  return body.replace(MARKER, (marker, n: string) => label(Number(n))?.words ?? marker);
}
