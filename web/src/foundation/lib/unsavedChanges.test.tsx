import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { createMemoryRouter, Link, Outlet, RouterProvider } from "react-router-dom";
import { expect, test } from "vitest";
import { ConfirmProvider } from "./confirm";
import { UnsavedChangesProvider, useUnsavedChanges } from "./unsavedChanges";

function Form() {
  const [words, setWords] = useState("");
  useUnsavedChanges(words !== "");
  return (
    <>
      <label>
        Words <input value={words} onChange={(e) => setWords(e.target.value)} />
      </label>
      <Link to="/other">Away</Link>
    </>
  );
}

function open() {
  const router = createMemoryRouter(
    [{ element: <UnsavedChangesProvider><Outlet /></UnsavedChangesProvider>, children: [{ path: "/", element: <Form /> }, { path: "/other", element: <p>Elsewhere</p> }] }],
    { initialEntries: ["/"] },
  );
  render(<ConfirmProvider><RouterProvider router={router} /></ConfirmProvider>);
  return userEvent.setup();
}

const closing = () => {
  const event = new Event("beforeunload", { cancelable: true });
  window.dispatchEvent(event);
  return event.defaultPrevented;
};

test("with nothing typed, leaving does not ask", async () => {
  const user = open();
  expect(closing()).toBe(false);
  await user.click(screen.getByRole("link", { name: "Away" }));
  expect(await screen.findByText("Elsewhere")).toBeInTheDocument();
});

test("with words typed, Stay keeps them and Leave goes", async () => {
  const user = open();
  await user.type(screen.getByRole("textbox"), "half a sentence");
  expect(closing()).toBe(true);
  await user.click(screen.getByRole("link", { name: "Away" }));
  expect(await screen.findByRole("dialog", { name: "Leave without saving?" })).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Stay" }));
  expect(screen.getByRole("textbox")).toHaveValue("half a sentence");
  await user.click(screen.getByRole("link", { name: "Away" }));
  await user.click(await screen.findByRole("button", { name: "Leave" }));
  expect(await screen.findByText("Elsewhere")).toBeInTheDocument();
  expect(closing()).toBe(false);
});
