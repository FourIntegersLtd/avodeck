import { render } from "@testing-library/react";
import { createRef } from "react";
import { expect, test, vi } from "vitest";
import { DictationBox } from "./DictationBox";

test("the box can hand its textarea to a caller and report focus, so a caller can find the caret", () => {
  const ref = createRef<HTMLTextAreaElement>();
  const onFocus = vi.fn();
  const { container } = render(<DictationBox caseId="c" context="x" label="Words" value="hello" onChange={() => {}} textareaRef={ref} onFocus={onFocus} />);
  const area = container.querySelector("textarea")!;
  expect(ref.current).toBe(area);
  area.focus();
  expect(onFocus).toHaveBeenCalledTimes(1);
});
