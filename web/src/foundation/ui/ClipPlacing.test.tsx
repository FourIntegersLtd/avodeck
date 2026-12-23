import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { axeViolations } from "../../test/render";
import { ClipPlacingProvider, useClipPlacing, type ClipPlacingApi } from "./ClipPlacing";
import type { ClipRef } from "./clipText";
import { ClipsPanel } from "./ClipsPanel";
import { ProseWithFigures, type ClipInfo } from "./ProseWithFigures";

const A = "11111111-1111-4111-8111-111111111111";
const B = "22222222-2222-4222-8222-222222222222";
const clips: ClipInfo[] = [
  { id: A, pageNo: 4, label: "Drug list" },
  { id: B, pageNo: 9, label: null },
];
const loadImage = (id: string) => Promise.resolve(`blob:${id}`);

let api: ClipPlacingApi;
function Grab() {
  api = useClipPlacing();
  return null;
}

function Section({ k, start, label, noRef }: { k: string; start: string; label?: string; noRef?: boolean }) {
  const [s, setS] = useState<{ body: string; refs: ClipRef[] }>({ body: start, refs: [] });
  return (
    <div data-testid={`section-${k}`}>
      <ProseWithFigures
        sectionKey={k}
        label={label}
        body={s.body}
        clipRefs={s.refs}
        clips={clips}
        loadImage={loadImage}
        onChange={(body, refs) => setS({ body, refs })}
        renderText={(p) => (
          <textarea aria-label={`${k} text ${p.index + 1}`} value={p.value} onChange={(e) => p.onChange(e.target.value)} onFocus={p.onFocus} ref={noRef ? undefined : p.textRef} />
        )}
      />
      <output data-testid={`body-${k}`}>{JSON.stringify([s.body, s.refs.map((r) => r.clip_id)])}</output>
    </div>
  );
}

function Screen({ withLabels }: { withLabels?: boolean }) {
  return (
    <ClipPlacingProvider>
      <Grab />
      <ClipsPanel clips={clips} loadImage={loadImage} />
      <Section k="a" start={"One\n\nTwo\n\nThree"} label={withLabels ? "Findings" : undefined} />
      <Section k="b" start="Other" />
    </ClipPlacingProvider>
  );
}

const state = (k: string) => JSON.parse(screen.getByTestId(`body-${k}`).textContent!) as [string, string[]];
// (the drag library keeps a status line of its own; this is ours)
const live = () => document.querySelector(".av-clips__live") as HTMLElement;
const addButtons = () => screen.getAllByRole("button", { name: /Add to report/ });

// jsdom has no layout: give each gap a place so the nearest one can be found. Gap n sits at y = 100n.
let spy: ReturnType<typeof vi.spyOn>;
beforeEach(() => {
  spy = vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
    const g = this.getAttribute("data-gap");
    const top = g === null ? 0 : Number(g) * 100;
    return { top, bottom: top + 20, left: 0, right: 500, width: 500, height: g === null ? 0 : 20, x: 0, y: top, toJSON: () => ({}) } as DOMRect;
  });
});
afterEach(() => spy.mockRestore());

describe("ClipsPanel", () => {
  test("a card for each clip with its picture, page number, name and Add to report", async () => {
    render(<Screen />);
    expect(screen.getByRole("heading", { name: "Clips" })).toBeInTheDocument();
    expect(screen.getByText("Page 4")).toBeInTheDocument();
    expect(screen.getByText("Page 9")).toBeInTheDocument();
    expect(screen.getByText("Drug list")).toBeInTheDocument();
    expect(addButtons()).toHaveLength(2);
    expect(await screen.findAllByRole("img")).toHaveLength(2);
    expect(addButtons()[0]!.className).toContain("av-button");
  });

  test("each card can be picked up, by a labelled handle", () => {
    render(<Screen />);
    expect(screen.getByRole("button", { name: /Drag clip from page 4/ })).toBeInTheDocument();
  });

  test("with no clips it says how to make one, in one sentence", () => {
    render(
      <ClipPlacingProvider>
        <ClipsPanel clips={[]} loadImage={loadImage} />
      </ClipPlacingProvider>,
    );
    expect(screen.getByText("You have no clips yet. Open a page in the reader and choose Clip to save part of it.")).toBeInTheDocument();
    expect(screen.queryByRole("button")).toBeNull();
  });

  test("has no accessibility violations jsdom can find", async () => {
    const { container } = render(<Screen />);
    expect(await axeViolations(container)).toEqual([]);
  });
});

describe("Add to report, the way that needs no dragging", () => {
  test("with nothing focused it asks the person to click in the report first, and changes nothing", async () => {
    const user = userEvent.setup();
    render(<Screen />);
    await user.click(addButtons()[0]!);
    expect(live()).toHaveTextContent("First click in the report where you want the clip, then choose Add to report again.");
    expect(state("a")[0]).toBe("One\n\nTwo\n\nThree");
    expect(screen.queryByText("In report")).toBeNull();
  });

  test("with only one section on the screen and nothing focused it goes at the end of that section, and says so", async () => {
    const user = userEvent.setup();
    render(
      <ClipPlacingProvider>
        <ClipsPanel clips={clips} loadImage={loadImage} />
        <Section k="only" start={"One\n\nTwo"} />
      </ClipPlacingProvider>,
    );
    await user.click(addButtons()[0]!);
    expect(state("only")).toEqual(["One\n\nTwo\n\n[[clip:1]]", [A]]);
    expect(live()).toHaveTextContent("Clip added at the end of the section");
  });

  test("with only one section, a caret used earlier still decides where the clip goes", async () => {
    const user = userEvent.setup();
    render(
      <ClipPlacingProvider>
        <ClipsPanel clips={clips} loadImage={loadImage} />
        <Section k="only" start={"One\n\nTwo\n\nThree"} />
      </ClipPlacingProvider>,
    );
    const box = screen.getByLabelText("only text 1") as HTMLTextAreaElement;
    fireEvent.focus(box);
    box.setSelectionRange(1, 1);
    await user.click(addButtons()[0]!);
    expect(state("only")[0]).toBe("One\n\n[[clip:1]]\n\nTwo\n\nThree");
  });

  test("with two sections on the screen and none focused it still asks for a click first", async () => {
    const user = userEvent.setup();
    render(<Screen />);
    await user.click(addButtons()[0]!);
    expect(state("a")[0]).toBe("One\n\nTwo\n\nThree");
    expect(state("b")[0]).toBe("Other");
  });

  test("with a text box focused it goes after the paragraph holding the caret, and says so", async () => {
    const user = userEvent.setup();
    render(<Screen />);
    const box = screen.getByLabelText("a text 1") as HTMLTextAreaElement;
    fireEvent.focus(box);
    box.setSelectionRange(8, 8); // inside "Two"
    await user.click(addButtons()[0]!);
    expect(state("a")).toEqual(["One\n\nTwo\n\n[[clip:1]]\n\nThree", [A]]);
    expect(live()).toHaveTextContent("Clip added after paragraph 2");
    expect(state("b")[0]).toBe("Other");
  });

  test("a section with a label names it in the announcement", async () => {
    const user = userEvent.setup();
    render(<Screen withLabels />);
    const box = screen.getByLabelText("a text 1") as HTMLTextAreaElement;
    fireEvent.focus(box);
    box.setSelectionRange(1, 1);
    await user.click(addButtons()[1]!);
    expect(live()).toHaveTextContent("Clip added after paragraph 1 in Findings");
  });

  test("if the caret cannot be found it goes at the end of the last focused section", async () => {
    const user = userEvent.setup();
    render(
      <ClipPlacingProvider>
        <ClipsPanel clips={clips} loadImage={loadImage} />
        <Section k="x" start={"One\n\nTwo"} noRef />
      </ClipPlacingProvider>,
    );
    fireEvent.focus(screen.getByLabelText("x text 1"));
    await user.click(addButtons()[0]!);
    expect(state("x")).toEqual(["One\n\nTwo\n\n[[clip:1]]", [A]]);
    expect(live()).toHaveTextContent("Clip added at the end of the section");
  });

  test("the focus goes to the section last focused, not the first", async () => {
    const user = userEvent.setup();
    render(<Screen />);
    const a = screen.getByLabelText("a text 1") as HTMLTextAreaElement;
    const b = screen.getByLabelText("b text 1") as HTMLTextAreaElement;
    fireEvent.focus(a);
    fireEvent.focus(b);
    b.setSelectionRange(0, 0);
    await user.click(addButtons()[1]!);
    expect(state("b")).toEqual(["Other\n\n[[clip:1]]", [B]]);
    expect(state("a")[0]).toBe("One\n\nTwo\n\nThree");
  });

  test("a placed card shows In report, and the same clip can be placed again", async () => {
    const user = userEvent.setup();
    render(<Screen />);
    const box = screen.getByLabelText("a text 1") as HTMLTextAreaElement;
    fireEvent.focus(box);
    box.setSelectionRange(0, 0);
    await user.click(addButtons()[0]!);
    expect(screen.getAllByText("In report")).toHaveLength(1);
    expect(addButtons()[0]).toHaveTextContent("Add to report again");
    const first = screen.getByLabelText("a text 1") as HTMLTextAreaElement;
    fireEvent.focus(first);
    first.setSelectionRange(0, 0);
    await user.click(addButtons()[0]!);
    expect(state("a")[1]).toEqual([A, A]);
    expect(state("a")[0]).toBe("One\n\n[[clip:1]]\n\n[[clip:2]]\n\nTwo\n\nThree");
  });
});

describe("dropping", () => {
  const drag = { clipId: A, src: "blob:a", name: "Drug list" };

  test("while a clip is carried over a section, that section becomes still blocks with the nearest gap open", () => {
    render(<Screen />);
    act(() => api.startDrag(drag));
    expect(screen.getByLabelText("a text 1")).toBeInTheDocument(); // nothing is over a section yet
    act(() => api.hoverAt("a", { x: 10, y: 105 }));
    const section = screen.getByTestId("section-a");
    expect(within(section).queryByRole("textbox")).toBeNull();
    expect(within(section).getByText("One")).toBeInTheDocument();
    expect(within(section).getAllByText("Put clip here")).toHaveLength(1);
    expect(section.querySelector('[data-gap="1"]')).toHaveAttribute("data-active", "true");
    expect(section.querySelector('[data-gap="0"]')).not.toHaveAttribute("data-active", "true");
    // other sections stay as they were
    expect(screen.getByLabelText("b text 1")).toBeInTheDocument();
    // moving the pointer moves the open gap
    act(() => api.hoverAt("a", { x: 10, y: 290 }));
    expect(section.querySelector('[data-gap="3"]')).toHaveAttribute("data-active", "true");
  });

  test("dropping puts the clip at the open gap of that section, announces it and leaves the others alone", () => {
    render(<Screen />);
    act(() => api.startDrag(drag));
    act(() => api.hoverAt("a", { x: 10, y: 105 }));
    act(() => api.endDrag(true));
    expect(state("a")).toEqual(["One\n\n[[clip:1]]\n\nTwo\n\nThree", [A]]);
    expect(state("b")[0]).toBe("Other");
    expect(live()).toHaveTextContent("Clip added after paragraph 1");
    expect(screen.getByLabelText("a text 1")).toBeInTheDocument(); // back to text boxes
    expect(screen.getAllByText("In report")).toHaveLength(1);
  });

  test("dropping above the first paragraph says it is at the start", () => {
    render(<Screen />);
    act(() => api.startDrag(drag));
    act(() => api.hoverAt("a", { x: 0, y: -50 }));
    act(() => api.endDrag(true));
    expect(state("a")[0]).toBe("[[clip:1]]\n\nOne\n\nTwo\n\nThree");
    expect(live()).toHaveTextContent("Clip added at the start of the section");
  });

  test("dropping outside every section does nothing", () => {
    render(<Screen />);
    act(() => api.startDrag(drag));
    act(() => api.hoverAt("a", { x: 10, y: 105 }));
    act(() => api.hoverAt(null, { x: 900, y: 900 }));
    act(() => api.endDrag(true));
    expect(state("a")[0]).toBe("One\n\nTwo\n\nThree");
    expect(state("b")[0]).toBe("Other");
    expect(screen.queryByText("In report")).toBeNull();
    expect(screen.getByLabelText("a text 1")).toBeInTheDocument();
  });

  test("cancelling a drag does nothing", () => {
    render(<Screen />);
    act(() => api.startDrag(drag));
    act(() => api.hoverAt("a", { x: 10, y: 105 }));
    act(() => api.endDrag(false));
    expect(state("a")[0]).toBe("One\n\nTwo\n\nThree");
    expect(screen.getByLabelText("a text 1")).toBeInTheDocument();
  });

  test("placeAt puts a clip at a chosen gap of any section", () => {
    render(<Screen />);
    let ok = false;
    act(() => {
      ok = api.placeAt(B, "b", 1);
    });
    expect(ok).toBe(true);
    expect(state("b")).toEqual(["Other\n\n[[clip:1]]", [B]]);
    act(() => {
      ok = api.placeAt(B, "nowhere", 0);
    });
    expect(ok).toBe(false);
  });

  test("read only sections are not drop targets", () => {
    render(
      <ClipPlacingProvider>
        <Grab />
        <ProseWithFigures sectionKey="r" body="One" clipRefs={[]} clips={clips} loadImage={loadImage} onChange={() => {}} readOnly renderText={(p) => <textarea aria-label="r" readOnly value={p.value} />} />
      </ClipPlacingProvider>,
    );
    let ok = true;
    act(() => {
      ok = api.placeAt(A, "r", 0);
    });
    expect(ok).toBe(false);
  });
});
