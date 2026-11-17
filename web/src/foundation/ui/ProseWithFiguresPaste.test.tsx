// Clip markers typed or pasted into a text box (decision 0040). Only "Add to report" makes a marker, so one that comes
// in with typed words is taken out; the body and refs the screen then saves pass the server's rules
// (api/app/core/contracts/clips.py `clip_problems`) and the figures already placed are not touched.
import { act, fireEvent, render, screen } from "@testing-library/react";
import { createRef, useState } from "react";
import { describe, expect, test, vi } from "vitest";
import type { ClipRef } from "./clipText";
import { ProseWithFigures, type ClipInfo, type ProseWithFiguresHandle } from "./ProseWithFigures";

const A = "11111111-1111-4111-8111-111111111111";
const clips: ClipInfo[] = [{ id: A, pageNo: 4, label: "Drug list" }];
const loadImage = (id: string) => Promise.resolve(`blob:${id}`);

function Editor({ start, startRefs, handle, seen }: { start: string; startRefs: ClipRef[]; handle?: React.Ref<ProseWithFiguresHandle>; seen: (body: string, refs: ClipRef[]) => void }) {
  const [state, setState] = useState({ body: start, refs: startRefs });
  return (
    <ProseWithFigures
      ref={handle}
      sectionKey="s"
      body={state.body}
      clipRefs={state.refs}
      clips={clips}
      loadImage={loadImage}
      onChange={(body, refs) => {
        seen(body, refs);
        setState({ body, refs });
      }}
      renderText={(p) => <textarea aria-label={`Text ${p.index + 1}`} value={p.value} onChange={(e) => p.onChange(e.target.value)} onFocus={p.onFocus} ref={p.textRef} />}
    />
  );
}

const boxes = () => screen.queryAllByRole("textbox", { name: /^Text \d+$/ });

/** The server's rules for a body and its refs: every marker alone on its line, numbered 1..k in order, each once, and
 * one ref for each. Returns the problems found (empty is a pass). */
function problemsOf(body: string, refs: ClipRef[]): string[] {
  const found: string[] = [];
  const marker = /\[\[clip:(\d+)\]\]/g;
  for (const line of body.split(/\r\n|\n|\r/)) {
    const here = [...line.matchAll(marker)];
    if (here.length > 0 && (line.replace(marker, "").trim() !== "" || here.length > 1)) found.push("not_alone");
  }
  const used = [...body.matchAll(marker)].map((m) => Number(m[1]));
  if (used.join() !== Array.from({ length: refs.length }, (_, i) => i + 1).join()) found.push("numbering");
  return found;
}

const start = "One.\n\n[[clip:1]]\n\nTwo.";
const startRefs: ClipRef[] = [{ clip_id: A }];

function paste(into: number, text: string, refs: ClipRef[] = startRefs) {
  const seen = vi.fn();
  render(<Editor start={start} startRefs={refs} seen={seen} />);
  fireEvent.change(boxes()[into]!, { target: { value: text } });
  expect(seen).toHaveBeenCalled();
  return seen.mock.lastCall as [string, ClipRef[]];
}

describe("typed or pasted clip markers", () => {
  test("a marker pasted in the middle of a line is taken out: body and refs still agree and the figure keeps its ref", () => {
    const [body, refs] = paste(0, "One, see [[clip:1]] above.");
    expect(body).toBe("One, see  above.\n\n[[clip:1]]\n\nTwo.");
    expect(refs).toEqual([{ clip_id: A }]);
    expect(problemsOf(body, refs)).toEqual([]);
  });

  test("a marker pasted alone on its own line is taken out too: only Add to report makes a figure", () => {
    const [body, refs] = paste(0, "One.\n[[clip:1]]\nMore.");
    expect(body).toBe("One.\n\nMore.\n\n[[clip:1]]\n\nTwo.");
    expect(refs).toEqual([{ clip_id: A }]);
    expect(problemsOf(body, refs)).toEqual([]);
  });

  test("a marker for a figure that does not exist is taken out, not silently left to be dropped", () => {
    const [body, refs] = paste(0, "One. [[clip:9]]");
    expect(body).toBe("One. \n\n[[clip:1]]\n\nTwo.");
    expect(refs).toEqual([{ clip_id: A }]);
    expect(problemsOf(body, refs)).toEqual([]);
  });

  test("markers with Windows line endings are taken out and the body and refs still agree", () => {
    const [body, refs] = paste(0, "One.\r\n[[clip:1]]\r\nMore.");
    expect(body.match(/\[\[clip:\d+\]\]/g)).toEqual(["[[clip:1]]"]);
    expect(body).toMatch(/\n\n\[\[clip:1\]\]\n\nTwo\.$/);
    expect(body).toContain("More.");
    expect(refs).toEqual([{ clip_id: A }]);
    expect(problemsOf(body, refs)).toEqual([]);
  });

  test("a marker pasted in the text after a figure leaves the figure and its caption alone", () => {
    const [body, refs] = paste(1, "Two [[clip:2]].", [{ clip_id: A, caption: "Drug list" }]);
    expect(body).toBe("One.\n\n[[clip:1]]\n\nTwo .");
    expect(refs).toEqual([{ clip_id: A, caption: "Drug list" }]);
  });

  test("words with no marker in them are reported as they were", () => {
    const [body, refs] = paste(0, "Plain words.");
    expect(body).toBe("Plain words.\n\n[[clip:1]]\n\nTwo.");
    expect(refs).toEqual(startRefs);
  });

  test("insertAtCaret still puts a citation marker in the words", () => {
    const handle = createRef<ProseWithFiguresHandle>();
    const seen = vi.fn();
    render(<Editor start={start} startRefs={startRefs} handle={handle} seen={seen} />);
    act(() => handle.current!.insertAtCaret(" [[cite:1]]"));
    expect(seen).toHaveBeenLastCalledWith("One.\n\n[[clip:1]]\n\nTwo. [[cite:1]]", startRefs);
  });
});
