// A note that cannot be copied says so, so the expert doesn't paste something else (R2-12).
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test, vi } from "vitest";
import { NoteView } from "./shared";
import { note } from "./testing";

test("a refused copy is said in plain words", async () => {
  const user = userEvent.setup();
  vi.spyOn(navigator.clipboard, "writeText").mockRejectedValue(new Error("refused"));
  render(<NoteView note={note("outside_expertise", {})} onClose={() => {}} />);
  await user.click(screen.getByRole("button", { name: "Copy the text" }));
  expect(screen.getByText("Copying did not work. Select the words and copy them yourself.")).toBeInTheDocument();
});
