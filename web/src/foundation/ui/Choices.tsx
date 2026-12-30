import { useId } from "react";

export interface ChoiceOption {
  value: string;
  label: string;
  disabled?: boolean;
  /** A line under the label that explains the choice. */
  hint?: string | null;
}

interface ChoiceProps {
  /** The group's name for assistive technology; shown above the pills unless `hideLabel`. */
  label: string;
  hideLabel?: boolean;
  /** The id of words already on screen that name the group; `label` is then not rendered again. */
  labelledBy?: string;
  name?: string;
  value: string | null;
  onChange: (value: string) => void;
  options: ChoiceOption[];
}

export const TICK = (
  <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true" focusable="false" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round">
    <path d="M5 12.5l4.5 4.5L19 7.5" />
  </svg>
);

/** One group of real radio buttons, so the keyboard and screen readers work without extra code. */
function RadioGroup({ label, hideLabel, labelledBy, name, value, onChange, options, groupClass, optionClass, selectedClass }: ChoiceProps & { groupClass: string; optionClass: string; selectedClass: string }) {
  const id = useId();
  const labelId = `${id}-label`;
  return (
    <div className="av-choice">
      {!labelledBy && (
        <span id={labelId} className={hideLabel ? "av-visually-hidden" : "av-choice__label"}>
          {label}
        </span>
      )}
      <div role="radiogroup" aria-labelledby={labelledBy ?? labelId} className={groupClass}>
        {options.map((option) => {
          const selected = option.value === value;
          const about = `${id}-${option.value}`;
          return (
            <label key={option.value} className={`${optionClass}${selected ? ` ${selectedClass}` : ""}`}>
              <input
                type="radio"
                className="av-visually-hidden"
                name={name ?? id}
                value={option.value}
                checked={selected}
                disabled={option.disabled}
                aria-labelledby={option.hint ? `${about}-label` : undefined}
                aria-describedby={option.hint ? `${about}-hint` : undefined}
                onChange={() => onChange(option.value)}
              />
              {/* The tick's room is always there, so picking a pill does not push the others along. */}
              {optionClass === "av-pill" ? <span className="av-pill__tick">{selected && TICK}</span> : selected && TICK}
              <span>
                <span id={`${about}-label`}>{option.label}</span>
                {option.hint && (
                  <span id={`${about}-hint`} className="av-muted av-choice-card__hint">
                    {option.hint}
                  </span>
                )}
              </span>
            </label>
          );
        })}
      </div>
    </div>
  );
}

/** Large pill choices (one answer): a tick marks the chosen pill. The amber variant is for things to look at. */
export function ChoicePills({ tone, ...props }: ChoiceProps & { tone?: "amber" }) {
  return <RadioGroup {...props} groupClass={`av-pill-group${tone === "amber" ? " av-pill-group--amber" : ""}`} optionClass="av-pill" selectedClass="av-pill--selected" />;
}

/** One answer from a short list where each may need a line of explanation: a stack of large cards. */
export function ChoiceCards(props: ChoiceProps) {
  return <RadioGroup {...props} groupClass="av-choice-cards" optionClass="av-choice-card" selectedClass="av-choice-card--selected" />;
}

/** A small switch between views of the same thing (list or lanes). */
export function Segmented(props: ChoiceProps) {
  return <RadioGroup {...props} groupClass="av-segmented" optionClass="av-segmented__option" selectedClass="av-segmented__option--selected" />;
}
