// The pure rules for placing clips in report text (decision 0040). The server's clip_problems must find nothing
// in anything these functions return; the marker rules are mirrored here by `problems()`.
import { describe, expect, test } from "vitest";
import {
  blocks,
  gapAtOffset,
  insertClip,
  joinBody,
  moveClip,
  paragraphs,
  removeClip,
  setCaption,
  splitBody,
  type ClipRef,
} from "./clipText";

const A = "11111111-1111-4111-8111-111111111111";
const B = "22222222-2222-4222-8222-222222222222";
const C = "33333333-3333-4333-8333-333333333333";
const ref = (id: string, caption?: string): ClipRef => (caption === undefined ? { clip_id: id } : { clip_id: id, caption });

const MARKER = /\[\[clip:(\d+)\]\]/g;
/** The server's rules (api/app/core/contracts/clips.py), as far as the browser can check them. */
function problems(body: string, refs: ClipRef[]): string[] {
  const out: string[] = [];
  for (const line of body.split("\n")) {
    const found = [...line.matchAll(MARKER)];
    if (found.length && (line.replace(MARKER, "").trim() || found.length > 1)) out.push("not_alone");
  }
  const used = [...body.matchAll(MARKER)].map((m) => Number(m[1]));
  used.forEach((n, i) => {
    if (n !== i + 1) out.push(`numbering:${n}`);
    if (n < 1 || n > refs.length) out.push(`unknown:${n}`);
  });
  if (used.length !== refs.length) out.push("unused");
  return out;
}

describe("splitBody and joinBody", () => {
  const bodies = [
    "",
    "No markers here.\n\nTwo paragraphs.",
    "[[clip:1]]",
    "[[clip:1]]\n\nAfter",
    "Before\n\n[[clip:1]]",
    "Before\n\n[[clip:1]]\n\nAfter",
    "[[clip:1]]\n\n[[clip:2]]\n[[clip:3]]",
    "A\n\n\n\n[[clip:1]]\r\n\r\nB [[cite:1]]",
    "Inline [[clip:1]] marker, not alone",
    "[[clip:007]] odd digits\n\n\n",
    "  \n[[clip:2]]  \n  trailing  ",
  ];
  test.each(bodies)("round trip is exact: %j", (body) => {
    expect(joinBody(splitBody(body))).toBe(body);
  });

  test("a body with no markers is one text segment holding all of it", () => {
    expect(splitBody("Just words\n\nmore")).toEqual([{ kind: "text", text: "Just words\n\nmore", lead: "", trail: "" }]);
    expect(splitBody("")).toEqual([{ kind: "text", text: "", lead: "", trail: "" }]);
  });

  test("segments alternate text, clip, text; the lines around a marker are kept out of the text", () => {
    const segs = splitBody("Before\n\n[[clip:1]]\n\nAfter");
    expect(segs.map((s) => s.kind)).toEqual(["text", "clip", "text"]);
    expect(segs[0]).toMatchObject({ text: "Before", trail: "\n\n" });
    expect(segs[1]).toMatchObject({ n: 1 });
    expect(segs[2]).toMatchObject({ text: "After", lead: "\n\n" });
  });

  test("leading, trailing and consecutive markers each have a text segment, possibly empty, around them", () => {
    const segs = splitBody("[[clip:1]]\n\n[[clip:2]]");
    expect(segs.map((s) => s.kind)).toEqual(["text", "clip", "text", "clip", "text"]);
    expect(segs[0]).toMatchObject({ text: "" });
    expect(segs[2]).toMatchObject({ text: "", lead: "\n\n" });
    expect(segs[4]).toMatchObject({ text: "" });
  });

  test("citation markers stay inside the text", () => {
    const segs = splitBody("See [[cite:1]] here\n\n[[clip:1]]");
    expect(segs[0]).toMatchObject({ text: "See [[cite:1]] here" });
  });
});

describe("paragraphs and blocks", () => {
  test("paragraphs are separated by blank lines; blank lines are not paragraphs", () => {
    expect(paragraphs("One\nstill one\n\nTwo\n \n\n\nThree\n")).toEqual(["One\nstill one", "Two", "Three"]);
    expect(paragraphs("")).toEqual([]);
  });

  test("blocks are paragraphs and figures in order, a figure line standing alone even without blank lines", () => {
    const b = blocks("One\n[[clip:1]]\nTwo\n\n[[clip:2]]");
    expect(b.map((x) => (x.kind === "clip" ? `clip${x.n}` : "text"))).toEqual(["text", "clip1", "text", "clip2"]);
  });
});

describe("insertClip", () => {
  const body = "One\n\nTwo\n\nThree";
  test("at the start, a middle gap and the end", () => {
    expect(insertClip(body, [], A, 0)).toEqual({ body: "[[clip:1]]\n\nOne\n\nTwo\n\nThree", refs: [ref(A)] });
    expect(insertClip(body, [], A, 2)).toEqual({ body: "One\n\nTwo\n\n[[clip:1]]\n\nThree", refs: [ref(A)] });
    expect(insertClip(body, [], A, 3)).toEqual({ body: "One\n\nTwo\n\nThree\n\n[[clip:1]]", refs: [ref(A)] });
  });

  test("into an empty body", () => {
    expect(insertClip("", [], A, 0)).toEqual({ body: "[[clip:1]]", refs: [ref(A)] });
  });

  test("a gap past the end or below zero is clamped", () => {
    expect(insertClip(body, [], A, 99).body).toBe("One\n\nTwo\n\nThree\n\n[[clip:1]]");
    expect(insertClip(body, [], A, -4).body).toBe("[[clip:1]]\n\nOne\n\nTwo\n\nThree");
  });

  test("a clip before an existing one renumbers both, and the refs follow the markers", () => {
    const start = "One\n\n[[clip:1]]\n\nTwo\n\n[[clip:2]]";
    const out = insertClip(start, [ref(A, "first"), ref(B)], C, 1);
    expect(out.body).toBe("One\n\n[[clip:1]]\n\n[[clip:2]]\n\nTwo\n\n[[clip:3]]");
    expect(out.refs).toEqual([ref(C), ref(A, "first"), ref(B)]);
    expect(problems(out.body, out.refs)).toEqual([]);
  });

  test("placing the same clip twice makes two refs with the same clip id", () => {
    const first = insertClip("One\n\nTwo", [], A, 1);
    const second = insertClip(first.body, first.refs, A, 3);
    expect(second.refs).toEqual([ref(A), ref(A)]);
    expect(second.body).toBe("One\n\n[[clip:1]]\n\nTwo\n\n[[clip:2]]");
    expect(problems(second.body, second.refs)).toEqual([]);
  });

  test("beside another figure, and with single-newline paragraphs", () => {
    const out = insertClip("One\n[[clip:1]]\nTwo", [ref(A)], B, 2);
    expect(out.body).toBe("One\n[[clip:1]]\n\n[[clip:2]]\n\nTwo");
    expect(problems(out.body, out.refs)).toEqual([]);
  });

  test("citation markers are never altered", () => {
    const text = "Claim [[cite:2]] and [[cite:1]].\n\nNext [[cite:3]]";
    const out = insertClip(text, [], A, 1);
    expect(out.body).toBe("Claim [[cite:2]] and [[cite:1]].\n\n[[clip:1]]\n\nNext [[cite:3]]");
  });

  test("blank lines between paragraphs are kept as they were", () => {
    expect(insertClip("One\n\n\n\nTwo", [], A, 1).body).toBe("One\n\n\n\n[[clip:1]]\n\nTwo");
  });
});

describe("moveClip", () => {
  const body = "One\n\n[[clip:1]]\n\nTwo\n\n[[clip:2]]";
  const refs = [ref(A), ref(B)];
  test("down passes one paragraph", () => {
    const out = moveClip(body, refs, 1, "down");
    expect(out.body).toBe("One\n\nTwo\n\n[[clip:1]]\n\n[[clip:2]]");
    expect(out.refs).toEqual(refs);
  });
  test("up passes one paragraph", () => {
    const out = moveClip(body, refs, 1, "up");
    expect(out.body).toBe("[[clip:1]]\n\nOne\n\nTwo\n\n[[clip:2]]");
  });
  test("passing another figure swaps their numbers and refs", () => {
    const out = moveClip("[[clip:1]]\n\n[[clip:2]]", refs, 2, "up");
    expect(out.body).toBe("[[clip:1]]\n\n[[clip:2]]");
    expect(out.refs).toEqual([ref(B), ref(A)]);
    expect(problems(out.body, out.refs)).toEqual([]);
  });
  test("moving up from the top or down from the bottom changes nothing", () => {
    expect(moveClip("[[clip:1]]\n\nOne", [ref(A)], 1, "up")).toEqual({ body: "[[clip:1]]\n\nOne", refs: [ref(A)] });
    expect(moveClip("One\n\n[[clip:1]]", [ref(A)], 1, "down")).toEqual({ body: "One\n\n[[clip:1]]", refs: [ref(A)] });
  });
  test("keeps the separators and the text of paragraphs exactly", () => {
    const out = moveClip("One [[cite:1]]\nline two\n\n\n[[clip:1]]\n\nTwo", [ref(A)], 1, "up");
    expect(out.body).toBe("[[clip:1]]\n\n\nOne [[cite:1]]\nline two\n\nTwo");
  });
});

describe("removeClip", () => {
  test("takes out the marker and one blank gap, then renumbers", () => {
    const out = removeClip("One\n\n[[clip:1]]\n\nTwo\n\n[[clip:2]]\n\nThree", [ref(A), ref(B, "cap")], 1);
    expect(out.body).toBe("One\n\nTwo\n\n[[clip:1]]\n\nThree");
    expect(out.refs).toEqual([ref(B, "cap")]);
    expect(problems(out.body, out.refs)).toEqual([]);
  });
  test("the first and last blocks, and the only block", () => {
    expect(removeClip("[[clip:1]]\n\nOne", [ref(A)], 1).body).toBe("One");
    expect(removeClip("One\n\n[[clip:1]]", [ref(A)], 1).body).toBe("One");
    expect(removeClip("[[clip:1]]", [ref(A)], 1)).toEqual({ body: "", refs: [] });
  });
  test("an unknown number changes nothing", () => {
    expect(removeClip("One\n\n[[clip:1]]", [ref(A)], 5)).toEqual({ body: "One\n\n[[clip:1]]", refs: [ref(A)] });
  });
});

describe("setCaption", () => {
  const refs = [ref(A), ref(B)];
  test("sets, trims to 300 characters and clears the caption", () => {
    const body = "[[clip:1]]\n\n[[clip:2]]";
    expect(setCaption(body, refs, 2, "Drug list").refs).toEqual([ref(A), ref(B, "Drug list")]);
    expect(setCaption(body, refs, 1, "x".repeat(400)).refs[0]!.caption).toHaveLength(300);
    expect(setCaption(body, [ref(A, "old"), ref(B)], 1, "").refs[0]).toEqual({ clip_id: A });
    expect(setCaption(body, refs, 2, "Drug list").body).toBe(body);
  });
});

describe("gapAtOffset", () => {
  const body = "One\n\nTwo\n\n[[clip:1]]\n\nThree";
  test("after the paragraph holding the caret, with how many paragraphs come before", () => {
    expect(gapAtOffset(body, 1)).toEqual({ gap: 1, paragraphs: 1 });
    expect(gapAtOffset(body, 7)).toEqual({ gap: 2, paragraphs: 2 });
    expect(gapAtOffset(body, body.length)).toEqual({ gap: 4, paragraphs: 3 });
  });
  test("a caret between paragraphs goes before the next block; an empty body is gap 0", () => {
    expect(gapAtOffset("One\n\nTwo", 4)).toEqual({ gap: 1, paragraphs: 1 });
    expect(gapAtOffset("", 0)).toEqual({ gap: 0, paragraphs: 0 });
  });
});
