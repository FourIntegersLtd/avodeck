// S11: entries dated before the subject was born or after today. The server keeps them off the ruler; they
// are listed here so the expert can check each against its page.
import type { Schemas } from "../../foundation/platform-client";
import { PageRef } from "../../foundation/ui";
import { useKindWord } from "./shared";
import { entryName } from "./TimelineBoard";
import { w } from "./words";

type Event = Schemas["Event"];

export function DoubtfulDates({ entries, onOpen }: { entries: Event[]; onOpen: (events: Event[], at?: string) => void }) {
  const word = useKindWord();
  if (!entries.length) return null;
  return (
    <section aria-labelledby="timeline-doubtful" className="av-card av-story-unplaced">
      <h3 id="timeline-doubtful">{w("timeline.doubtful")}</h3>
      <p className="av-muted">{w("timeline.doubtful_hint")}</p>
      <ul className="av-understand-list">
        {entries.map((e) => (
          <li key={e.fact_id} className="av-story-unplaced__row">
            <button type="button" className="av-story-unplaced__open" data-facts={e.fact_id} onClick={() => onOpen([e], e.fact_id)}>
              {entryName(e, word)}
            </button>
            <PageRef page={e.page_no} />
          </li>
        ))}
      </ul>
    </section>
  );
}
