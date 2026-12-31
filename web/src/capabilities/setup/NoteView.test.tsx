// A drafted note can be copied, sent from the expert's own email, or closed.
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test, vi } from "vitest";
import { mail } from "../../foundation/lib/mail";
import { NoteView } from "./shared";
import { note } from "./testing";

const drafted = note("outside_expertise", {
  items: [{ question_id: "a1111111-1111-4111-8111-111111111111", number: 2, para_ref: "4(b)", text: "Did delay cause harm?", label_key: null }],
  recipients: [{ id: "d1111111-1111-4111-8111-111111111111", name: "Ms Rees", firm: "Rees & Co", email: "rees@example.test", type_key: "lawyer" }],
});
const TEXT = [
  "A question outside my expertise",
  "I've read the letter of instruction. I think this question may be outside my expertise:",
  "Question 2: Did delay cause harm?",
].join("\n\n");

test("a note can be copied", async () => {
  const user = userEvent.setup();
  render(<NoteView note={drafted} onClose={() => {}} />);
  await user.click(screen.getByRole("button", { name: "Copy the text" }));
  expect(await navigator.clipboard.readText()).toBe(TEXT);
  expect(screen.getByText("Copied.")).toBeInTheDocument();
});

test("a note can be sent from the expert's own email, or closed", async () => {
  const open = vi.spyOn(mail, "open").mockImplementation(() => {});
  const close = vi.fn();
  const user = userEvent.setup();
  render(<NoteView note={drafted} onClose={close} />);
  await user.click(screen.getByRole("button", { name: "Send from my email" }));
  const [subject, ...body] = TEXT.split("\n\n");
  expect(open).toHaveBeenCalledWith(`mailto:rees@example.test?subject=${encodeURIComponent(subject!)}&body=${encodeURIComponent(body.join("\n\n"))}`);
  await user.click(screen.getByRole("button", { name: "Close" }));
  expect(close).toHaveBeenCalled();
});
