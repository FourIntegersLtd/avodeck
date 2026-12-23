// R-13: "which question, which side", once, for every screen that sends a fact to Points against.
import { screen, within } from "@testing-library/react";
import { expect, test, vi } from "vitest";
import { axeViolations, renderUi } from "../../test/render";
import { QuestionSidePicker } from "./index";

const props = {
  questions: [{ value: "q1", label: "1. Zz first" }, { value: "q2", label: "2. Zz second" }],
  question: "q1",
  sides: [{ value: "for", label: "Zz for" }, { value: "against", label: "Zz against" }],
  side: null,
};

test("asks which question and which side, and hands each answer back", async () => {
  const onQuestion = vi.fn();
  const onSide = vi.fn();
  const { user, container } = renderUi(<QuestionSidePicker {...props} onQuestion={onQuestion} onSide={onSide} />);
  const question = screen.getByRole("radiogroup", { name: "Which question?" });
  expect(within(question).getByRole("radio", { name: "1. Zz first" })).toBeChecked();
  await user.click(within(question).getByRole("radio", { name: "2. Zz second" }));
  await user.click(within(screen.getByRole("radiogroup", { name: "Which side?" })).getByRole("radio", { name: "Zz against" }));
  expect(onQuestion).toHaveBeenCalledWith("q2");
  expect(onSide).toHaveBeenCalledWith("against");
  expect(screen.queryByRole("alert")).toBeNull();
  expect(await axeViolations(container)).toEqual([]);
});

test("a screen may use its own words, and says what is still missing", () => {
  renderUi(
    <QuestionSidePicker {...props} onQuestion={() => {}} onSide={() => {}} questionLabel="Zz question" sideLabel="Zz side" problem="Zz choose a side" />,
  );
  expect(screen.getByRole("radiogroup", { name: "Zz question" })).toBeInTheDocument();
  expect(screen.getByRole("radiogroup", { name: "Zz side" })).toBeInTheDocument();
  expect(screen.getByRole("alert")).toHaveTextContent("Zz choose a side");
});
