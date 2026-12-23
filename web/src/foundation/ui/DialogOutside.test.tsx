// A-01: a click outside a dialog closes it, unless something has been typed or the dialog
// shows something that is only shown once.
import { screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { expect, test } from "vitest";
import { renderUi } from "../../test/render";
import { Dialog } from "./Dialog";

function Host({ stayOpen }: { stayOpen?: boolean }) {
  const [open, setOpen] = useState(true);
  return open ? (
    <Dialog title="Sure?" stayOpen={stayOpen} onClose={() => setOpen(false)}>
      <input aria-label="Name" />
    </Dialog>
  ) : null;
}

// Radix starts listening for outside presses a tick after the dialog opens.
const settle = () => new Promise((r) => setTimeout(r, 20));
const backdrop = () => document.querySelector(".av-dialog-backdrop") as HTMLElement;

test("a click outside closes the dialog", async () => {
  const { user } = renderUi(<Host />);
  await settle();
  await user.click(backdrop());
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

test("a click outside keeps the dialog once something has been typed", async () => {
  const { user } = renderUi(<Host />);
  await settle();
  await user.type(screen.getByLabelText("Name"), "a");
  await user.click(backdrop());
  expect(screen.getByRole("dialog", { name: "Sure?" })).toBeInTheDocument();
});

test("a dialog marked to stay open ignores a click outside", async () => {
  const { user } = renderUi(<Host stayOpen />);
  await settle();
  await user.click(backdrop());
  expect(screen.getByRole("dialog", { name: "Sure?" })).toBeInTheDocument();
});
