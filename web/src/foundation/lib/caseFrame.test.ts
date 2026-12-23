// U-010: the case type is named in the pack's words, never a tidied-up key.
import { expect, test } from "vitest";
import { launchPack } from "../../test/fixtures";
import { caseSubtitle } from "./caseFrame";

const item = { case_type: "some-key", due_date: null } as Parameters<typeof caseSubtitle>[0];

test("the line under the case name uses the pack's name for the case type", () => {
  const pack = { ...launchPack, case_type_name: "The pack's own words" }; // until regenerated
  expect(caseSubtitle(item, pack)).toBe("The pack's own words");
});

test("without a name from the pack it shows nothing rather than a key", () => {
  const pack = { ...launchPack, case_type_name: undefined };
  expect(caseSubtitle(item, pack)).toBe("");
});
