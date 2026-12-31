// S11 List: every entry in the window in date order, under month headings. Each row opens the same side panel as
// the board, so the two views differ only in how the entries are laid out.
import type { Schemas } from "../../foundation/platform-client";
import { ListRow, StatusMark } from "../../foundation/ui";
import { useHighlightAttrs } from "./highlight";
import type { ChronologyEntry } from "./chronologyEntries";
import { axisIso, DateToCheck, longDate, NotCheckedTag, statusOf, useKindWord, useNotChecked } from "./shared";
import { dateToCheck, entryLabel } from "./TimelineBoard";
import { w } from "./words";
import { formatDay } from "../../foundation/i18n/dates";

type Event = Schemas["Event"];
type Bar = Schemas["Series"];
type Item = { one: ChronologyEntry; same: ChronologyEntry[]; bar?: Bar };

/** Entries of one day share a row: a whole lane's where the server says so (its pack rule), else one series'. */
function byDay(rows: ChronologyEntry[], bars: Bar[], lanes: string[]): Item[] {
  const out = new Map<string, Item>();
  for (const e of rows) {
    const bar = bars.find((b) => b.key === e.series_key);
    const day = axisIso(e);
    const id = day && lanes.includes(e.laneKey) ? `${e.laneKey}|${day}` : bar ? `${bar.key}|${day}` : e.fact_id;
    const item = out.get(id);
    if (item) item.same.push(e);
    else out.set(id, { one: e, same: [e], bar });
  }
  return [...out.values()];
}


function byMonth(entries: ChronologyEntry[]): { key: string; title: string; rows: ChronologyEntry[] }[] {
  const out: { key: string; title: string; rows: ChronologyEntry[] }[] = [];
  for (const e of entries) {
    const iso = axisIso(e);
    const key = iso ? iso.slice(0, 7) : "none";
    let group = out.at(-1);
    if (!group || group.key !== key) {
      group = { key, title: iso ? formatDay(`${key}-01`, undefined, "monthYear") : w("common.no_date"), rows: [] };
      out.push(group);
    }
    group.rows.push(e);
  }
  return out;
}

function Row({ event, selected, onOpen }: { event: ChronologyEntry; selected: boolean; onOpen: (events: Event[], at?: string) => void }) {
  const word = useKindWord();
  const notChecked = useNotChecked()(event);
  const attrs = useHighlightAttrs(event.question_ids);
  const where = event.laneLabel ? event.laneLabel : w("timeline.unplaced");
  return (
    <div className="av-calm-row" data-facts={event.fact_id} {...attrs}>
      <ul className="av-calm-rows">
        <ListRow
          mark={<StatusMark status={event.has_finding ? "look" : statusOf(event.status)} />}
          title={
            <>
              {w("timeline.list.title", { label: entryLabel(event, word), where, page: event.page_no })}
              {notChecked && <> <NotCheckedTag /></>}
              {dateToCheck(event) && <> <DateToCheck /></>}
            </>
          }
          quote={event.summary || undefined}
          expanded={selected}
          onToggle={() => onOpen([event], event.fact_id)}
        />
      </ul>
    </div>
  );
}

function DayRow({ item, selected, onOpen }: { item: Item; selected: boolean; onOpen: (events: Event[], at?: string) => void }) {
  const { one, same } = item;
  // a row of several series is named after its lane, never after one of them
  const bar = same.every((e) => e.series_key === one.series_key) ? item.bar : undefined;
  const unchecked = useNotChecked();
  const attrs = useHighlightAttrs([...new Set(same.flatMap((e) => e.question_ids))]);
  const worst = same.find((e) => e.has_finding) ? "look" : statusOf((same.find((e) => !e.checked) ?? one).status);
  return (
    <div className="av-calm-row" data-facts={same.map((e) => e.fact_id).join(" ")} {...attrs}>
      <ul className="av-calm-rows">
        <ListRow
          mark={<StatusMark status={worst} />}
          title={
            <>
              {w("timeline.list.series", { label: bar?.label ?? one.laneLabel, count: same.length, date: longDate(axisIso(one)) })}
              {same.some((e) => unchecked(e)) && <> <NotCheckedTag /></>}
              {same.some(dateToCheck) && <> <DateToCheck /></>}
            </>
          }
          quote={same.map((e) => e.summary).filter(Boolean).join(" · ") || undefined}
          expanded={selected}
          onToggle={() => onOpen(same, one.fact_id)}
        />
      </ul>
    </div>
  );
}

export function TimelineChronology({
  entries,
  bars = [],
  groupedLanes = [],
  selectedId,
  onOpen,
}: {
  entries: ChronologyEntry[];
  bars?: Bar[];
  /** Lanes shown as one row a day. */
  groupedLanes?: string[];
  numbers?: Record<string, number>;
  selectedId?: string | null;
  onOpen: (events: Event[], at?: string) => void;
}) {
  if (entries.length === 0) return <p className="av-muted">{w("timeline.nothing")}</p>;
  return (
    <section className="av-understand-chronology av-calm-card" data-testid="timeline-chronology" aria-label={w("timeline.view.list")}>
      {byMonth(entries).map((month) => (
        <section key={month.key} className="av-story-month" aria-labelledby={`month-${month.key}`}>
          <h4 id={`month-${month.key}`} className="av-story-month__head">
            {month.title}
          </h4>
          {byDay(month.rows, bars, groupedLanes).map((item) =>
            item.same.length > 1 ? (
              <DayRow key={item.one.fact_id} item={item} selected={item.same.some((e) => e.fact_id === selectedId)} onOpen={onOpen} />
            ) : (
              <Row key={item.one.fact_id} event={item.one} selected={selectedId === item.one.fact_id} onOpen={onOpen} />
            ),
          )}
        </section>
      ))}
    </section>
  );
}
