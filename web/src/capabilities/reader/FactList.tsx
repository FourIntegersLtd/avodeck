// "What we found on this page" as one quiet list: a hairline-separated row for each suggestion, the
// chosen row opened in place (its fact card), the others closed. Up and down move through the rows.
import { useRef, type KeyboardEvent, type ReactNode } from "react";
import { t } from "../../foundation/i18n";
import type { Schemas } from "../../foundation/platform-client";
import { Button, cx, ProgressBar } from "../../foundation/ui";
import { kindLabel, longDate } from "./data";
import { w } from "./words";

type Fact = Schemas["FactOut"];
type Mark = "please_check" | "not_checked" | "checked" | "not_right";

const markOf = (f: Fact, checkWhenCited: boolean): Mark =>
  f.status === "rejected"
    ? "not_right"
    : (f.status === "verified" || f.status === "edited") && !f.needs_recheck
      ? "checked"
      : checkWhenCited && f.status === "suggested" && !f.needs_recheck
        ? "not_checked"
        : "please_check";

function StatusMark({ mark }: { mark: Mark }) {
  return (
    <span className={`rd-mark-s rd-mark-s--${mark}`} role="img" aria-label={mark === "not_checked" ? w("read.not_checked_yet") : t(`ui.status.${mark}`)}>
      {mark === "checked" && (
        <svg width="14" height="14" viewBox="0 0 24 24" aria-hidden="true" focusable="false" fill="none" stroke="currentColor" strokeWidth="3.5" strokeLinecap="round" strokeLinejoin="round">
          <path d="M5 12.5l4.5 4.5L19 7" />
        </svg>
      )}
      {mark === "not_right" && (
        <svg width="12" height="12" viewBox="0 0 24 24" aria-hidden="true" focusable="false" fill="none" stroke="currentColor" strokeWidth="3.5" strokeLinecap="round">
          <path d="M6 6l12 12M18 6L6 18" />
        </svg>
      )}
    </span>
  );
}

export function FactList({
  pack,
  facts,
  done,
  total,
  checkWhenCited = false,
  focus,
  onFocus,
  onCheckSet,
  busy = false,
  children,
}: {
  pack: Schemas["CasePack"];
  facts: Fact[];
  /** The server's count of suggestions dealt with, out of `total`. */
  done: number;
  total: number;
  /** Flag `verify_at_cite`: no count of checked findings; a finding is checked when it is cited. */
  checkWhenCited?: boolean;
  focus: string | null;
  onFocus: (id: string) => void;
  /** "These are all right" for one set of results on this page (decision 0041). */
  onCheckSet?: (facts: Fact[]) => void;
  busy?: boolean;
  /** The fact card for the open row. */
  children: (fact: Fact) => ReactNode;
}) {
  const list = useRef<HTMLUListElement>(null);
  const kinds = Array.from(new Set(facts.map((f) => f.kind)));
  const groups = kinds.map((kind) => ({ kind, facts: facts.filter((f) => f.kind === kind) }));
  const order = groups.flatMap((g) => g.facts);

  function onKey(e: KeyboardEvent<HTMLUListElement>) {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    const from = (e.target as HTMLElement).closest<HTMLElement>("[data-fact]");
    if (!(e.target as HTMLElement).closest(".rd-row__head") || !from) return;
    e.preventDefault();
    const to = order[order.findIndex((f) => f.id === from.dataset.fact) + (e.key === "ArrowDown" ? 1 : -1)];
    if (!to) return;
    onFocus(to.id);
    list.current?.querySelector<HTMLElement>(`[data-fact="${to.id}"] .rd-row__head`)?.focus();
  }

  /** The pack's measured results (a value and its unit), one set for each date, two or more to a set. */
  function sets(group: Fact[]): Fact[][] {
    const fields = (pack.fact_kinds.find((k) => k.key === group[0]?.kind)?.fields ?? {}) as Record<string, unknown>;
    if (!onCheckSet || !("value" in fields && "unit" in fields)) return [];
    // A date to check, or a result the reading marked, is looked at one at a time, never passed with the rest.
    const open = group.filter((f) => f.status === "suggested" && f.value && !f.needs_recheck && f.date_basis !== "please_check");
    const dates = Array.from(new Set(open.map((f) => f.event_date)));
    return dates.map((d) => open.filter((f) => f.event_date === d)).filter((s) => s.length > 1);
  }

  const setButtons = (group: Fact[]) =>
    sets(group).map((set, _, all) => (
      <li key={`s-${set[0]!.id}`} className="rd-set">
        {all.length > 1 && <p className="rd-hint">{longDate(set[0]!.event_date)}</p>}
        <Button variant="secondary" disabled={busy} onClick={() => onCheckSet?.(set)}>
          {w("read.check_set")}
        </Button>
      </li>
    ));

  const row = (f: Fact) => {
    const open = f.id === focus;
    const mark = markOf(f, checkWhenCited);
    const date = longDate(f.event_date);
    return (
      <li key={f.id} data-fact={f.id} className={cx("rd-row", open && "rd-row--open", mark !== "please_check" && mark !== "not_checked" && "rd-row--done")}>
        <button type="button" className="rd-row__head" aria-expanded={open} onClick={() => onFocus(f.id)}>
          <StatusMark mark={mark} />
          <span className="rd-row__text">
            <span className="rd-row__meta">
              <span>{kindLabel(pack, f.kind)}</span>
              {date && " · "}
              {date && <span>{date}</span>}
            </span>
            <span className="rd-row__words">{`“${f.value ?? ""}”`}</span>
            {/* The open card says it itself; a checked date needs no note. */}
            {!open && f.status === "suggested" && f.date_basis === "please_check" && <span className="rd-entry__check">{w("transcript.date_unclear")}</span>}
          </span>
        </button>
        {open && children(f)}
      </li>
    );
  };

  return (
    <div className="rd-list">
      {checkWhenCited ? (
        <p className="rd-list__note">{w("read.cite_note")}</p>
      ) : (
        <div className="rd-list__count">
          <p>{w("read.checked_of", { done, total })}</p>
          <div className="rd-list__prog">
            <ProgressBar value={done} max={total || 1} label={w("read.checked_of", { done, total })} />
          </div>
        </div>
      )}
      <ul ref={list} className="rd-list__rows" aria-label={w("read.found")} onKeyDown={onKey}>
        {groups.length > 1
          ? groups.flatMap((g) => [
              <li key={`h-${g.kind}`} className="rd-group">
                <h3 className="rd-group__head">{`${kindLabel(pack, g.kind)} (${g.facts.length})`}</h3>
              </li>,
              ...g.facts.map(row),
              ...setButtons(g.facts),
            ])
          : [...facts.map(row), ...setButtons(facts)]}
      </ul>
    </div>
  );
}
