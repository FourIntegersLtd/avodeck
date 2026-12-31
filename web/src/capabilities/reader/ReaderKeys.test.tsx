// Screen 09 keys (U-054): a single letter that saves something does nothing until the expert switches such
// keys on, or while a box is being drawn, a dialog or a menu is open. A key pressed while a page loads waits.
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { forgetPages } from "../../foundation/lib/pageImageCache";
import { launchPack } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { CASE_ID, fact } from "./testData";
import { keysOn, mockReader, moreTools } from "./testing";
import { forgetView } from "./viewer";
import "./index";

beforeEach(() => {
  forgetPages();
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:page"), revokeObjectURL: vi.fn() }));
});
afterEach(forgetView);

const PATH = `/cases/${CASE_ID}/read/118`;
const article = () => screen.findByRole("article", { name: /Dr P consultation/ });

test("keys that save do nothing until switched on; moving between pages still works", async () => {
  const api = mockReader(launchPack);
  const { user, router } = renderAt(PATH);
  await screen.findByRole("button", { name: "I've read this page" });
  await screen.findByRole("img", { name: "Page 118" });
  await user.keyboard("rt");
  await user.keyboard("j");
  await waitFor(() => expect(router.state.location.pathname).toBe(`/cases/${CASE_ID}/read/119`));
  // The next page has been fetched and drawn, so anything the earlier keys sent has arrived too.
  await screen.findByRole("img", { name: "Page 119" });
  expect(api.reads).toHaveLength(0);
  expect(api.turns).toHaveLength(0);
});

test("switching them on is in Keyboard shortcuts", async () => {
  const api = mockReader(launchPack);
  const { user } = renderAt(PATH);
  await screen.findByRole("button", { name: "I've read this page" });
  const menu = await moreTools(user);
  await user.click(within(menu).getByRole("menuitem", { name: "Keyboard shortcuts" }));
  const shortcuts = await screen.findByRole("dialog", { name: "Keyboard shortcuts" });
  await user.click(within(shortcuts).getByRole("checkbox", { name: "Use single keys to mark and turn pages" }));
  await user.keyboard("{Escape}");
  await user.keyboard("r");
  await waitFor(() => expect(api.reads).toHaveLength(1));
});

test("they are off while a box is being drawn or a menu is open", async () => {
  keysOn();
  const api = mockReader(launchPack, { alreadyRead: true });
  const { user } = renderAt(PATH);
  await article();
  await moreTools(user);
  await user.keyboard("1t");
  await user.click(screen.getByRole("menuitemcheckbox", { name: "Clip" }));
  await user.keyboard("1ct");
  // Moving on still works; once the next page is drawn, anything the earlier keys sent has arrived too.
  await user.keyboard("j");
  await screen.findByRole("img", { name: "Page 119" });
  expect(api.verifies).toHaveLength(0);
  expect(api.turns).toHaveLength(0);
});

test("they are off while a dialog is open", async () => {
  keysOn();
  const api = mockReader(launchPack, { alreadyRead: true, facts: [fact(1, { status: "verified" })] });
  const { user } = renderAt(PATH);
  await user.click(await screen.findByRole("button", { name: "Send to Points against" }));
  await screen.findByRole("dialog");
  await user.keyboard("1tr");
  // With the dialog closed the same turn key works; only that one turn was ever sent.
  await user.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  await user.keyboard("t");
  await waitFor(() => expect(api.turns).not.toHaveLength(0));
  expect(api.turns).toHaveLength(1);
  expect(api.verifies).toHaveLength(0);
});

test("a key pressed while the next page loads waits for it", async () => {
  keysOn();
  const api = mockReader(launchPack);
  renderAt(PATH);
  await screen.findByRole("img", { name: "Page 118" });
  fireEvent.keyDown(document.body, { key: "j" });
  fireEvent.keyDown(document.body, { key: "r" });
  await waitFor(() => expect(api.reads.map((r) => r.page)).toEqual([119]));
});
