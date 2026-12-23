// N-046 (trial half): with no copy on the device the search cannot ask whether the report is served (it works
// with no connection), so it says plainly that a copy needs the served report first.
import { screen } from "@testing-library/react";
import { expect, test } from "vitest";
import { renderAt } from "../../test/render";
import { memoryStore, setCopyStore } from "./offline";
import { CASE } from "./testing";

test("with no copy, says the report has to be served before a copy can be made", async () => {
  setCopyStore(memoryStore());
  renderAt(`/cases/${CASE}/witness-box`);
  expect(await screen.findByText(/A copy can only be made once your report has been served\./)).toBeInTheDocument();
});
