// N-029: every foundation "pick one" marks the chosen answer the same way, with a tick.
import { screen } from "@testing-library/react";
import { expect, test } from "vitest";
import { renderUi } from "../../test/render";
import { Segmented } from "./Choices";

test("the view switch marks the chosen option with the same tick as the other choices", () => {
  renderUi(
    <Segmented label="View" value="list" onChange={() => {}} options={[{ value: "list", label: "List" }, { value: "lanes", label: "Lanes" }]} />,
  );
  expect(screen.getByRole("radio", { name: "List" }).closest("label")?.querySelector("svg")).not.toBeNull();
  expect(screen.getByRole("radio", { name: "Lanes" }).closest("label")?.querySelector("svg")).toBeNull();
});
