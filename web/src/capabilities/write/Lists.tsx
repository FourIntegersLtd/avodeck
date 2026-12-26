// The left column's two shared pieces (S15): a section heading that opens and closes, and a long list that draws
// its first few. Both only choose what is drawn: nothing is filtered or re-ordered.
import { useId, useState, type ReactNode } from "react";
import { Button } from "../../foundation/ui";
import { w } from "./words";

/** A card headed by a button. `region` false when what is inside is already a named region. */
export function Disclosure({ title, count, startOpen = false, region = true, className, children }: {
  title: string;
  count: number;
  startOpen?: boolean;
  region?: boolean;
  className?: string;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(startOpen);
  const titleId = useId();
  const bodyId = useId();
  const Card = region ? "section" : "div";
  return (
    <Card className={`av-card ${className ?? ""}`} aria-labelledby={region ? titleId : undefined} data-chips>
      <h3 className="av-write-disclosure">
        <button type="button" aria-expanded={open} aria-controls={bodyId} onClick={() => setOpen((v) => !v)}>
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="M9 5l7 7-7 7" />
          </svg>
          <span id={titleId}>{title}</span>{" "}
          <span className="av-write-badge">{count}</span>
        </button>
      </h3>
      <div id={bodyId} hidden={!open}>
        {open && children}
      </div>
    </Card>
  );
}

/** The first `first` of the items, in their order, and a button for the rest. Shown all, the list scrolls itself. */
export function ShortList<T>({ items, first, as: List = "div", className, open, children }: {
  /** Set by a caller that needs to show all of them itself. */
  open?: [boolean, (all: boolean) => void];
  items: T[];
  first: number;
  as?: "div" | "ul";
  className?: string;
  children: (item: T) => ReactNode;
}) {
  const own = useState(false);
  const [all, setAll] = open ?? own;
  return (
    <>
      <List className={`${className ?? ""} ${all ? "av-write-scroll" : ""}`}>{(all ? items : items.slice(0, first)).map(children)}</List>
      {items.length > first && (
        <Button variant="quiet" onClick={() => setAll(!all)}>
          {all ? w("opinion.show_fewer") : w("opinion.show_all", { count: items.length })}
        </Button>
      )}
    </>
  );
}
