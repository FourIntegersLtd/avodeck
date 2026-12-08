// Screen 09 with the flag `verify_at_cite` on: after "I've read this page" the findings show as highlights and a
// plain list. Nothing counts, queues or opens by itself, and Next page is free. Correct, Not right and Change a
// detail stay on every finding. A finding is checked when it is cited (the Write screens). Flag off: as today.
import { screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { launchPack } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { forgetPages } from "../../foundation/lib/pageImageCache";
import { forgetSearch } from "./search";
import { CASE_ID, fact, factId } from "./testData";
import { mockReader } from "./testing";
import "./index";

beforeEach(() => {
  forgetPages();
  forgetSearch();
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:page"), revokeObjectURL: vi.fn() }));
});

const PATH = `/cases/${CASE_ID}/read/118`;
const ON = { verify_at_cite: true };
const list = () => screen.findByRole("list", { name: "What we found on this page" });
const THREE = () => [fact(1), fact(2), fact(3, { value: "Third", status: "verified" })];

describe("with verify_at_cite on", () => {
  test("shows no checked count and no progress bar", async () => {
    mockReader(launchPack, { alreadyRead: true, facts: THREE(), flags: ON });
    renderAt(PATH);
    await list();
    expect(screen.queryByText(/of \d+ checked/)).not.toBeInTheDocument();
    expect(screen.queryByRole("progressbar", { name: /checked/ })).not.toBeInTheDocument();
  });

  test("marks a finding that was not checked as Not checked yet, and a checked one as Checked by you", async () => {
    mockReader(launchPack, { alreadyRead: true, facts: THREE(), flags: ON });
    renderAt(PATH);
    const rows = within(await list()).getAllByRole("listitem");
    expect(await within(rows[0]!).findByRole("img", { name: "Not checked yet" })).toBeInTheDocument();
    expect(within(rows[2]!).getByRole("img", { name: "Checked by you" })).toBeInTheDocument();
    expect(screen.queryByRole("img", { name: "Please check" })).not.toBeInTheDocument();
  });

  test("no finding opens by itself, every finding is still highlighted on the page", async () => {
    mockReader(launchPack, { alreadyRead: true, facts: THREE(), flags: ON });
    renderAt(PATH);
    await list();
    expect(await screen.findByTestId(`highlight-${factId(1)}`)).toBeInTheDocument();
    expect(screen.getByTestId(`highlight-${factId(2)}`)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Correct" })).not.toBeInTheDocument();
  });

  test("says in plain words that a finding can be checked now or when it is used", async () => {
    mockReader(launchPack, { alreadyRead: true, facts: THREE(), flags: ON });
    renderAt(PATH);
    await list();
    expect(await screen.findByText("You can check any finding now. Otherwise we ask when you use it in your report.")).toBeVisible();
  });

  test("a finding still opens with Correct, Not right and Change a detail", async () => {
    mockReader(launchPack, { alreadyRead: true, facts: THREE(), flags: ON });
    const { user } = renderAt(PATH);
    const rows = within(await list()).getAllByRole("listitem");
    await user.click(within(rows[0]!).getByRole("button", { name: /Dr P consultation/ }));
    expect(within(rows[0]!).getByRole("button", { name: "Correct" })).toBeVisible();
    expect(within(rows[0]!).getByRole("button", { name: "Not right" })).toBeVisible();
    expect(within(rows[0]!).getByRole("button", { name: /Change a detail/ })).toBeVisible();
  });

  test("after Correct the next finding does not open by itself", async () => {
    const api = mockReader(launchPack, { alreadyRead: true, facts: THREE(), flags: ON });
    const { user } = renderAt(PATH);
    const rows = within(await list()).getAllByRole("listitem");
    await user.click(within(rows[0]!).getByRole("button", { name: /Dr P consultation/ }));
    await user.click(within(rows[0]!).getByRole("button", { name: "Correct" }));
    await waitFor(() => expect(api.verifies).toHaveLength(1));
    const after = within(await list()).getAllByRole("listitem");
    await waitFor(() => expect(within(after[0]!).getByRole("img", { name: "Checked by you" })).toBeInTheDocument());
    expect(within(after[1]!).queryByRole("button", { name: "Correct" })).not.toBeInTheDocument();
  });

  test("Next page is open with findings not checked", async () => {
    mockReader(launchPack, { alreadyRead: true, facts: THREE(), flags: ON });
    renderAt(PATH);
    await list();
    expect(screen.getByRole("button", { name: "Next page" })).toBeEnabled();
  });
});

describe("with verify_at_cite off, or when the flags cannot be read", () => {
  test.each([[{}], [{ verify_at_cite: false }], ["error" as const]])("the screen is as today (%j)", async (flags) => {
    mockReader(launchPack, { alreadyRead: true, facts: THREE(), flags });
    renderAt(PATH);
    const rows = within(await list()).getAllByRole("listitem");
    expect(await screen.findByText("1 of 3 checked")).toBeVisible();
    expect(within(rows[0]!).getByRole("img", { name: "Please check" })).toBeInTheDocument();
    expect(within(rows[0]!).getByRole("button", { name: "Correct" })).toBeVisible();
    expect(screen.queryByText(/we ask when you use it/)).not.toBeInTheDocument();
  });
});
