// Screen 9c, audit row R9-04: when we unticked words we had ticked ourselves, the records are still sorted by the old
// ones until the expert confirms the issues again. The reading order says so, with the way to the issues. The number is
// the server's.
import { screen, within } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import type { Schemas } from "../../foundation/platform-client";
import { fixturePack, launchPack } from "../../test/fixtures";
import { http, json, server } from "../../test/api";
import { axeViolations, renderAt } from "../../test/render";
import { CASE_ID } from "./testData";
import { mockReader } from "./testing";
import "./index";

const C = `/v1/cases/${CASE_ID}`;
const PATH = `/cases/${CASE_ID}/read/reading-order`;

function shown(pack: Schemas["CasePack"], unticked: number | undefined, status: Schemas["PileList"]["status"] = "ready") {
  mockReader(pack, { flags: { focus_filter: true } });
  server.use(
    http.get(`${C}/entries`, () =>
      json({ status, focus_version: 1, counts: { match: 0 }, terms: [], entries: [], next_cursor: null, core_total: 0, core_read: 0, ...(unticked === undefined ? {} : { unticked_for_you: unticked }) }),
    ),
    http.get(`${C}/focus/searches`, () => json({ focus_version: 1, searches: [] })),
  );
  return renderAt(PATH);
}
const link = () => screen.queryByRole("link", { name: "Check your issues" });

describe.each([
  { name: "launch packs", pack: launchPack },
  { name: "fixture packs", pack: fixturePack },
])("Words we unticked, under the $name", ({ pack }) => {
  test.each([
    [1, "We unticked 1 word that Avodeck had ticked for you. Check your issues and confirm them again, then this list will be sorted again."],
    [12, "We unticked 12 words that Avodeck had ticked for you. Check your issues and confirm them again, then this list will be sorted again."],
  ])("with %i, the reading order says so and leads to the issues", async (count, message) => {
    const { container } = shown(pack, count);
    const text = await screen.findByText(message);
    expect(text).toBeVisible();
    expect(link()).toHaveAttribute("href", `/cases/${CASE_ID}/issues`);
    const groups = await screen.findByRole("navigation", { name: "Groups of entries" });
    expect(text.compareDocumentPosition(groups) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy(); // above the lists
    expect(within(groups).queryByText(message)).toBeNull();
    expect(await axeViolations(container)).toEqual([]);
  });
});

test("it is said while the records are being sorted as well", async () => {
  shown(launchPack, 3, "scoring");
  expect(await screen.findByText(/^We unticked 3 words/)).toBeVisible();
  expect(link()).toBeVisible();
});

test.each([[0], [undefined]])("with %s, nothing is said", async (count) => {
  shown(launchPack, count);
  expect(await screen.findByRole("navigation", { name: "Groups of entries" })).toBeVisible();
  expect(screen.queryByText(/^We unticked/)).toBeNull();
  expect(link()).toBeNull();
});
