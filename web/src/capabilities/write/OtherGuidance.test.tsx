// N-036: guidance that matches no asked question stands apart, under its own heading.
import { screen, within } from "@testing-library/react";
import { expect, test } from "vitest";
import { CASE_A } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { Q1, serve, workspace } from "./testing";

const other = { code: "g2", title: "Guidance two", source: "Source two", url: null, in_force_from: "2023-08-01", in_force_to: null };

test("unmatched guidance has its own heading with a count", async () => {
  serve("launch", { workspace: { ...workspace("launch"), other_guidance: [other] } as never });
  renderAt(`/cases/${CASE_A}/opinion?q=${Q1}`);
  const heading = await screen.findByRole("heading", { name: "Other guidance in force that day, not matched to the questions (1)" });
  const apart = heading.closest("div")!;
  expect(within(apart).getByText("Guidance two")).toBeInTheDocument();
  expect(within(apart).queryByText("Guidance one")).not.toBeInTheDocument();
});
