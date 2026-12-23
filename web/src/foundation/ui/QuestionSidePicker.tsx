import { t } from "../i18n";
import { ChoicePills, type ChoiceOption } from "./Choices";

export interface QuestionSidePickerProps {
  questions: ChoiceOption[];
  question: string | null;
  onQuestion: (value: string) => void;
  sides: ChoiceOption[];
  side: string | null;
  onSide: (value: string) => void;
  /** The screen's own words for the two groups, when it has them. */
  questionLabel?: string;
  sideLabel?: string;
  /** What is still missing, said under the choices. */
  problem?: string | null;
}

/** "Which question, which side": the two groups and nothing else. The screen keeps the answers and the buttons. */
export function QuestionSidePicker({ questions, question, onQuestion, sides, side, onSide, questionLabel, sideLabel, problem }: QuestionSidePickerProps) {
  return (
    <>
      <ChoicePills label={questionLabel ?? t("picker.which_question")} value={question} onChange={onQuestion} options={questions} />
      <ChoicePills label={sideLabel ?? t("picker.which_side")} value={side} onChange={onSide} options={sides} />
      {problem && <p role="alert">{problem}</p>}
    </>
  );
}
