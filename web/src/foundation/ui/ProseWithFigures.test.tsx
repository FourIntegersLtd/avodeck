import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createRef, useState } from "react";
import { afterEach, describe, expect, test, vi } from "vitest";
import { axeViolations } from "../../test/render";
import type { ClipRef } from "./clipText";
import { ProseWithFigures, type ClipInfo, type ProseWithFiguresHandle } from "./ProseWithFigures";

const A = "11111111-1111-4111-8111-111111111111";
const B = "22222222-2222-4222-8222-222222222222";
const GONE = "99999999-9999-4999-8999-999999999999";
const clips: ClipInfo[] = [
  { id: A, pageNo: 4, label: "Drug list" },
  { id: B, pageNo: 9, label: null },
];

const loadImage = vi.fn((id: string) => Promise.resolve(`blob:${id}`));
afterEach(() => loadImage.mockClear());

function Editor({
  start,
  startRefs = [],
  readOnly,
  handle,
  onOpenPage,
  seen,
}: {
  start: string;
  startRefs?: ClipRef[];
  readOnly?: boolean;
  handle?: React.Ref<ProseWithFiguresHandle>;
  onOpenPage?: (pageNo: number) => void;
  seen?: (body: string, refs: ClipRef[]) => void;
}) {
  const [state, setState] = useState({ body: start, refs: startRefs });
  return (
    <ProseWithFigures
      ref={handle}
      sectionKey="s"
      body={state.body}
      clipRefs={state.refs}
      clips={clips}
      loadImage={loadImage}
      onOpenPage={onOpenPage}
      readOnly={readOnly}
      onChange={(body, refs) => {
        seen?.(body, refs);
        setState({ body, refs });
      }}
      renderText={(p) => (
        <textarea aria-label={`Text ${p.index + 1}`} readOnly={p.readOnly} value={p.value} onChange={(e) => p.onChange(e.target.value)} onFocus={p.onFocus} ref={p.textRef} />
      )}
    />
  );
}

const boxes = () => screen.queryAllByRole("textbox", { name: /^Text \d+$/ });

describe("ProseWithFigures without clips", () => {
  test("renders exactly one text box with the body, and typing reports the new body and the same refs", async () => {
    const user = userEvent.setup();
    const seen = vi.fn();
    render(<Editor start="Plain words" seen={seen} />);
    expect(boxes()).toHaveLength(1);
    expect(boxes()[0]).toHaveValue("Plain words");
    await user.type(boxes()[0]!, "!");
    expect(seen).toHaveBeenLastCalledWith("Plain words!", []);
    expect(screen.queryByRole("figure")).toBeNull();
    expect(loadImage).not.toHaveBeenCalled();
  });

  test("an empty body is one empty text box", () => {
    render(<Editor start="" />);
    expect(boxes()).toHaveLength(1);
  });
});

describe("ProseWithFigures with clips", () => {
  const body = "One\n\n[[clip:1]]\n\nTwo\n\n[[clip:2]]";
  const refs: ClipRef[] = [{ clip_id: A }, { clip_id: B, caption: "Later note" }];

  test("shows text, figure, text, figure, text in order, with the picture and the page wording", async () => {
    render(<Editor start={body} startRefs={refs} />);
    expect(boxes().map((b) => (b as HTMLTextAreaElement).value)).toEqual(["One", "Two", ""]);
    const figures = screen.getAllByRole("figure");
    expect(figures).toHaveLength(2);
    expect(within(figures[0]!).getByText("Figure, page 4")).toBeInTheDocument();
    expect(within(figures[1]!).getByText("Figure, page 9")).toBeInTheDocument();
    await waitFor(() => expect(within(figures[0]!).getByRole("img")).toHaveAttribute("src", `blob:${A}`));
    expect(loadImage).toHaveBeenCalledWith(A);
  });

  test("each figure has Move up, Move down, Remove and Open page, all on the 52px design-system button", () => {
    render(<Editor start={body} startRefs={refs} onOpenPage={() => {}} />);
    const first = screen.getAllByRole("figure")[0]!;
    for (const name of ["Move up", "Move down", "Remove", "Open page"]) {
      const button = within(first).getByRole("button", { name });
      expect(button.className).toContain("av-button");
    }
  });

  test("Move down, Move up and Remove change the body and renumber", async () => {
    const user = userEvent.setup();
    const seen = vi.fn();
    render(<Editor start={body} startRefs={refs} seen={seen} />);
    await user.click(within(screen.getAllByRole("figure")[0]!).getByRole("button", { name: "Move down" }));
    expect(seen).toHaveBeenLastCalledWith("One\n\nTwo\n\n[[clip:1]]\n\n[[clip:2]]", refs);
    await user.click(within(screen.getAllByRole("figure")[1]!).getByRole("button", { name: "Move up" }));
    expect(seen).toHaveBeenLastCalledWith("One\n\nTwo\n\n[[clip:1]]\n\n[[clip:2]]", [refs[1], refs[0]]);
    await user.click(within(screen.getAllByRole("figure")[0]!).getByRole("button", { name: "Remove" }));
    expect(seen).toHaveBeenLastCalledWith("One\n\nTwo\n\n[[clip:1]]", [refs[0]]);
    expect(screen.getAllByRole("figure")).toHaveLength(1);
  });

  test("the first figure cannot move above the top and the last cannot move below the bottom", () => {
    render(<Editor start={"[[clip:1]]\n\nOne"} startRefs={[{ clip_id: A }]} />);
    expect(screen.getByRole("button", { name: "Move up" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Move down" })).toBeEnabled();
  });

  test("Open page tells the screen which page", async () => {
    const user = userEvent.setup();
    const onOpenPage = vi.fn();
    render(<Editor start={body} startRefs={refs} onOpenPage={onOpenPage} />);
    await user.click(within(screen.getAllByRole("figure")[1]!).getByRole("button", { name: "Open page" }));
    expect(onOpenPage).toHaveBeenCalledWith(9);
  });

  test("without onOpenPage there is no Open page button", () => {
    render(<Editor start={body} startRefs={refs} />);
    expect(screen.queryByRole("button", { name: "Open page" })).toBeNull();
  });

  test("the caption box shows the caption, allows 300 characters and edits only that ref", async () => {
    const user = userEvent.setup();
    const seen = vi.fn();
    render(<Editor start={body} startRefs={refs} seen={seen} />);
    const [first, second] = screen.getAllByRole("textbox", { name: "Caption (optional)" });
    expect(second).toHaveValue("Later note");
    expect(first).toHaveAttribute("maxlength", "300");
    await user.type(first!, "X");
    expect(seen).toHaveBeenLastCalledWith(body, [{ clip_id: A, caption: "X" }, refs[1]]);
  });

  test("typing in the text after a figure keeps the marker alone on its line", async () => {
    const user = userEvent.setup();
    const seen = vi.fn();
    render(<Editor start={"[[clip:1]]\n\n[[clip:2]]"} startRefs={[{ clip_id: A }, { clip_id: B }]} seen={seen} />);
    expect(boxes()).toHaveLength(3);
    await user.type(boxes()[1]!, "Between");
    expect(seen).toHaveBeenLastCalledWith("[[clip:1]]\n\nBetween\n\n[[clip:2]]", [{ clip_id: A }, { clip_id: B }]);
  });

  test("a clip that is not in the list shows a plain unavailable state with Remove only", async () => {
    const user = userEvent.setup();
    const seen = vi.fn();
    render(<Editor start={"One\n\n[[clip:1]]"} startRefs={[{ clip_id: GONE }]} seen={seen} />);
    const figure = screen.getByRole("figure");
    expect(within(figure).getByText("This clip is no longer available.")).toBeInTheDocument();
    expect(within(figure).getAllByRole("button")).toHaveLength(1);
    expect(loadImage).not.toHaveBeenCalled();
    await user.click(within(figure).getByRole("button", { name: "Remove" }));
    expect(seen).toHaveBeenLastCalledWith("One", []);
  });

  test("a picture that will not load says so in plain words", async () => {
    loadImage.mockRejectedValueOnce(new Error("no"));
    render(<Editor start={"[[clip:1]]"} startRefs={[{ clip_id: A }]} />);
    expect(await screen.findByText("The picture could not be loaded.")).toBeInTheDocument();
  });

  test("read only: no figure buttons, no caption box, text boxes read only", () => {
    render(<Editor start={body} startRefs={refs} readOnly />);
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.queryByRole("textbox", { name: "Caption (optional)" })).toBeNull();
    expect(screen.getByText("Later note")).toBeInTheDocument();
    expect(boxes()[0]).toHaveAttribute("readonly");
  });

  test("has no accessibility violations jsdom can find", async () => {
    const { container } = render(<Editor start={body} startRefs={refs} onOpenPage={() => {}} />);
    await waitFor(() => expect(screen.getAllByRole("img")).toHaveLength(2));
    expect(await axeViolations(container)).toEqual([]);
  });
});

describe("the handle that callers use to insert a citation at the caret", () => {
  test("reports the last focused text box and the caret as a position in the whole body", async () => {
    const handle = createRef<ProseWithFiguresHandle>();
    render(<Editor start={"One\n\n[[clip:1]]\n\nTwo"} startRefs={[{ clip_id: A }]} handle={handle} />);
    expect(handle.current!.getCaret()).toBeNull();
    const second = boxes()[1] as HTMLTextAreaElement;
    fireEvent.focus(second);
    second.setSelectionRange(2, 2);
    expect(handle.current!.getCaret()).toEqual({ segment: 2, offset: 2, bodyOffset: "One\n\n[[clip:1]]\n\nTw".length });
  });

  test("insertAtCaret puts the words at the caret of the last focused box and reports the new body", async () => {
    const handle = createRef<ProseWithFiguresHandle>();
    const seen = vi.fn();
    render(<Editor start={"One\n\n[[clip:1]]\n\nTwo"} startRefs={[{ clip_id: A }]} handle={handle} seen={seen} />);
    const first = boxes()[0] as HTMLTextAreaElement;
    fireEvent.focus(first);
    first.setSelectionRange(3, 3);
    act(() => handle.current!.insertAtCaret(" [[cite:1]]"));
    expect(seen).toHaveBeenLastCalledWith("One [[cite:1]]\n\n[[clip:1]]\n\nTwo", [{ clip_id: A }]);
    expect(boxes()[0]).toHaveValue("One [[cite:1]]");
  });

  test("insertAtCaret with nothing focused goes at the end of the last text box", () => {
    const handle = createRef<ProseWithFiguresHandle>();
    const seen = vi.fn();
    render(<Editor start={"One\n\n[[clip:1]]\n\nTwo"} startRefs={[{ clip_id: A }]} handle={handle} seen={seen} />);
    act(() => handle.current!.insertAtCaret(" [[cite:1]]"));
    expect(seen).toHaveBeenLastCalledWith("One\n\n[[clip:1]]\n\nTwo [[cite:1]]", [{ clip_id: A }]);
  });
});

describe("the handle that callers use to keep the caret when they tidy what was typed", () => {
  /** A screen that turns every "x" typed into "yy", as a screen renumbering a citation marker changes its words. */
  function Tidy({ handle }: { handle: React.RefObject<ProseWithFiguresHandle> }) {
    const [body, setBody] = useState("One\n\n[[clip:1]]\n\nTwo");
    return (
      <ProseWithFigures
        ref={handle}
        sectionKey="s"
        body={body}
        clipRefs={[{ clip_id: A }]}
        clips={clips}
        loadImage={loadImage}
        onChange={(typed) => {
          const caret = handle.current!.getBodyCaret();
          const tidy = typed.replaceAll("x", "yy");
          if (tidy !== typed && caret !== null) handle.current!.placeCaret(tidy, caret + (tidy.length - typed.length));
          setBody(tidy);
        }}
        renderText={(p) => (
          <textarea aria-label={`Text ${p.index + 1}`} value={p.value} onChange={(e) => p.onChange(e.target.value)} onFocus={p.onFocus} ref={p.textRef} />
        )}
      />
    );
  }

  test("getBodyCaret is the caret in the whole body as just typed, and null before any box is used", async () => {
    const handle = createRef<ProseWithFiguresHandle>();
    const carets: (number | null)[] = [];
    render(<Editor start={"One\n\n[[clip:1]]\n\nTwo"} startRefs={[{ clip_id: A }]} handle={handle} seen={() => carets.push(handle.current!.getBodyCaret())} />);
    expect(handle.current!.getBodyCaret()).toBeNull();
    const user = userEvent.setup();
    await user.type(boxes()[1]!, "!");
    expect(carets.at(-1)).toBe("One\n\n[[clip:1]]\n\nTwo!".length);
  });

  test("placeCaret keeps the caret at the edit when the screen changes the words it was given", async () => {
    const handle = createRef<ProseWithFiguresHandle>();
    const user = userEvent.setup();
    render(<Tidy handle={handle} />);
    const second = boxes()[1] as HTMLTextAreaElement;
    await user.click(second);
    second.setSelectionRange(1, 1);
    await user.keyboard("x");
    await waitFor(() => expect(boxes()[1]).toHaveValue("Tyywo"));
    expect((boxes()[1] as HTMLTextAreaElement).selectionStart).toBe(3); // after the words typed, not at the end
  });
});
