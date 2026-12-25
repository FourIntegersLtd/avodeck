// S11 The timeline. Lanes, their order and their words come from the API (the case's pack); this screen only
// draws them. Filters (window, status, question, day) are sent to the server, which does the filtering.
// The ribbon shows the whole record; the board or the list shows the window; the side panel shows one entry.
import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { useParams, useSearchParams } from "react-router-dom";
import { t } from "../../foundation/i18n";
import { screenPath } from "../../foundation/lib/screens";
import { useRecordsAdded } from "../../foundation/lib/useRecordsAdded";
import { useResource } from "../../foundation/lib/useResource";
import { api, unwrap, type Schemas } from "../../foundation/platform-client";
import { Button, LinkButton, LoadError, Loading, Menu, MenuItem, MenuSection, NoRecordsYet, SegmentedControl, SplitDivider, Updating } from "../../foundation/ui";
import { chronologyEntries } from "./chronologyEntries";
import { DoubtfulDates } from "./DoubtfulDates";
import { casePath, DateToCheck, GuidanceChanged } from "./shared";
import { dateToCheck, splitForTrack, TimelineBoard } from "./TimelineBoard";
import { TimelineChronology } from "./TimelineChronology";
import { TimelineFooter } from "./TimelineFooter";
import { TimelineInspector, TimelineInspectorEmpty } from "./TimelineInspector";
import { HighlightProvider } from "./highlight";
import { useRibbonData } from "./ribbonData";
import { TimelineRibbon } from "./TimelineRibbon";
import { lastTwoYearsWindow, periodDefaultDates } from "./timelineTimeWindow";
import { w } from "./words";
import { formatDay, formatNumber } from "../../foundation/i18n/dates";

export { axisIso } from "./shared";
export { splitForTrack } from "./TimelineBoard";

const SPLIT_DEFAULT = 72;
const SPLIT_MIN = 40;
const SPLIT_MAX = 85;


/** Nothing on the timeline at all: says to add the records when none are there (N-047), else draws it as usual. */
function EmptyRecord({ caseId, actions, children }: { caseId: string; actions?: string[] | null; children: ReactNode }) {
  const records = useRecordsAdded(caseId);
  if (records.loading && records.added === undefined) return <Loading />;
  return records.added === false ? <NoRecordsYet caseId={caseId} actions={actions} level={3} /> : children;
}

type Event = Schemas["Event"];
type ViewMode = "board" | "list";
type WindowPreset = "period" | "whole" | "last_two" | "custom";

export function Timeline() {
  const { caseId = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const [status, setStatus] = useState("");
  const [questionId, setQuestionId] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [windowPreset, setWindowPreset] = useState<WindowPreset>("whole");
  const [periodSeeded, setPeriodSeeded] = useState(false);
  const [seenOn, setSeenOn] = useState("");
  const [dayOn, setDayOn] = useState(false);
  // The list comes first; the chart is one control away and stays in the address for Back.
  const view: ViewMode = params.get("view") === "chart" ? "board" : "list";
  const [more, setMore] = useState(false);
  const [here, setHere] = useState<Event[]>([]);
  // How much of the surface the board takes; the divider moves it, the entry panel has the rest.
  const [splitPct, setSplitPct] = useState(SPLIT_DEFAULT);
  const surfaceRef = useRef<HTMLDivElement>(null);
  const opener = useRef<Element | null>(null);
  const lastCounts = useRef<Schemas["TimelineCounts"] | null>(null);
  const lastOptions = useRef<string[]>([]);
  const day = /^\d{4}-\d{2}-\d{2}$/.test(seenOn) ? seenOn : "";

  const asked = useResource(() => unwrap(api.GET("/v1/cases/{case_id}/questions", { params: { path: { case_id: caseId }, query: { answerable: true } } })), [caseId], { cache: "understand/Timeline#Timeline:asked" });
  const caseRow = useResource(() => unwrap(api.GET("/v1/cases/{case_id}", casePath(caseId))), [caseId], { cache: "understand/Timeline#Timeline:caseRow" });
  // The ribbon always shows the whole record (as it stood on the chosen day), whatever the window and filters.
  const whole = useRibbonData(caseId, day);
  const recordRange = whole.data?.range ?? null;
  // The first view is the whole record. Choosing the instruction period (or, without one, the last two years)
  // asks for and draws nothing until it is applied: it would show the record's own span and then jump.
  const windowReady =
    windowPreset !== "period" ||
    periodSeeded ||
    (!caseRow.loading && !whole.loading && periodDefaultDates(caseRow.data, recordRange) === null);
  const windowed = useRibbonData(caseId, day, from, to, windowReady && (from !== "" || to !== ""));
  const found = useResource(async () => {
    if (!windowReady) return null;
    const query: Record<string, string> = {};
    if (status === "verified" || status === "suggested") query.status = status;
    if (status === "not_linked" || status === "things_to_look") query.only = status;
    if (day) query.as_seen_on = day;
    if (questionId) query.question_id = questionId;
    if (from) query.from = from;
    if (to) query.to = to;
    return unwrap(api.GET("/v1/cases/{case_id}/timeline", { params: { path: { case_id: caseId }, query: query as never } }));
  }, [caseId, status, questionId, from, to, day, windowReady]);

  useEffect(() => {
    if (windowPreset !== "period" || periodSeeded) return;
    const dates = periodDefaultDates(caseRow.data, recordRange);
    if (dates) {
      setFrom(dates.from);
      setTo(dates.to);
      setPeriodSeeded(true);
    }
  }, [windowPreset, periodSeeded, caseRow.data, recordRange]);

  const choosePreset = (preset: WindowPreset) => {
    setWindowPreset(preset);
    if (preset === "whole") {
      setFrom("");
      setTo("");
    } else if (preset === "period") {
      setPeriodSeeded(false);
    } else if (preset === "last_two" && recordRange) {
      const dates = lastTwoYearsWindow(recordRange);
      setFrom(dates.from);
      setTo(dates.to);
    }
  };

  const data = found.data ?? undefined;
  // A new window or filter is loading behind the lanes already drawn: say so, and dim them until it arrives.
  const updating = found.loading && !!data;
  const order = useMemo(() => (data ? chronologyEntries(data) : []), [data]);
  const entryId = params.get("entry");
  const doubtful = data?.doubtful ?? [];
  const current = entryId ? (order.find((e) => e.fact_id === entryId) ?? doubtful.find((e) => e.fact_id === entryId) ?? null) : null;
  const panelHere = current && here.some((e) => e.fact_id === current.fact_id) ? here : current ? [current] : [];

  const open = useCallback(
    (events: Event[], at?: string) => {
      opener.current = document.activeElement;
      setHere(events);
      const next = new URLSearchParams(params);
      next.set("entry", at ?? events[0]!.fact_id);
      setParams(next);
    },
    [params, setParams],
  );
  const select = (event: Event) => {
    const next = new URLSearchParams(params);
    next.set("entry", event.fact_id);
    setParams(next, { replace: true });
  };
  const close = useCallback(() => {
    const id = params.get("entry");
    const next = new URLSearchParams(params);
    next.delete("entry");
    setParams(next);
    setHere([]);
    const back = opener.current?.isConnected ? opener.current : id ? document.querySelector(`[data-facts~="${id}"]`) : null;
    if (back instanceof HTMLElement) requestAnimationFrame(() => back.focus());
    opener.current = null;
  }, [params, setParams]);

  const showAs = (next: ViewMode) => {
    const search = new URLSearchParams(params);
    if (next === "board") search.set("view", "chart");
    else search.delete("view");
    setParams(search, { replace: true });
  };

  const c = data?.counts ?? lastCounts.current;
  if (data?.counts) lastCounts.current = data.counts;
  const numbers = Object.fromEntries((asked.data?.questions ?? []).map((q) => [q.id, q.number]));
  const seenTitle = data?.as_seen_title ?? w("timeline.day_fallback");
  const switchDay = (on: boolean) => {
    setDayOn(on);
    if (!on) setSeenOn("");
  };
  const split = data ? splitForTrack(data) : null;
  if (data) lastOptions.current = data.status_options;
  const statusItems = c
    ? [
        { value: "verified", label: t("ui.status.checked"), n: c.checked },
        { value: "suggested", label: t("ui.status.please_check"), n: c.please_check },
        { value: "things_to_look", label: t("ui.status.look"), n: c.things_to_look },
        { value: "not_linked", label: w("timeline.not_linked"), n: c.not_linked },
      ].filter((it) => lastOptions.current.includes(it.value))
    : [];
  const statusWord = status === "" ? w("timeline.filter.status.all") : (statusItems.find((it) => it.value === status)?.label ?? "");
  const questionWord = questionId && numbers[questionId] !== undefined ? t("ui.qchip", { n: numbers[questionId] }) : w("timeline.filter.question.all");
  const spanFrom = from || recordRange?.first || "";
  const spanTo = to || recordRange?.last || "";
  // The record's own first or last month may rest on a date that needs checking; dates the reader chose do not.
  // An end is in doubt when every entry in its month is a date to check.
  const unsureEnd = (day: string) => {
    const there = order.filter((e) => !!e.event_date && e.event_date.startsWith(day.slice(0, 7)));
    return there.length > 0 && there.every(dateToCheck);
  };
  const spanUnsure = (!from && unsureEnd(spanFrom)) || (!to && unsureEnd(spanTo));
  const spanText = spanFrom && spanTo ? `${formatDay(`${spanFrom.slice(0, 7)}-01`, undefined, "monthYearShort")} – ${formatDay(`${spanTo.slice(0, 7)}-01`, undefined, "monthYearShort")}` : "";
  const undated = data?.counts?.undated ?? 0;
  const showUndatedBanner = !!split && undated > 0 && !split.lanes.some((l) => l.events.length > 0) && split.unplaced.length > 0;

  const stage = data && split ? (
        <div className="av-story-stage">
        {updating && <div className="av-story-updating"><Updating label={w("timeline.updating")} /></div>}
        <div
          className="av-story-layout av-story-layout--open av-story-layout--split av-busy-dim"
          aria-busy={updating}
          ref={surfaceRef}
          style={{ "--tl-split": `${splitPct}%` } as CSSProperties}
        >
          <div className="av-stack av-story-layout__main">
            <GuidanceChanged codes={data.guidance_changed} />
            {showUndatedBanner && (
              <div className="av-card av-understand-undated-banner" data-testid="timeline-undated-banner">
                <p>{w("timeline.undated_banner", { count: undated })}</p>
                <LinkButton to={screenPath("reader", { caseId }) ?? `/cases/${caseId}`} arrow>
                  {w("timeline.undated_banner_link")}
                </LinkButton>
              </div>
            )}
            {view === "board" ? (
              <TimelineBoard caseId={caseId} data={data} from={from} to={to} numbers={numbers} selectedId={current?.fact_id} windowed={from || to ? windowed.data : whole.data} onOpen={open} />
            ) : (
              <>
                <TimelineChronology entries={order} bars={data.lanes.flatMap((l) => l.series ?? [])} groupedLanes={data.lanes.filter((l) => l.grouped_by_day).map((l) => l.key)} numbers={numbers} selectedId={current?.fact_id} onOpen={open} />
                <TimelineFooter listed caseId={caseId} shown={order.length} total={order.length} sources={data.sources} found={data.counts?.things_to_look ?? 0} />
              </>
            )}
            <DoubtfulDates entries={doubtful} onOpen={open} />
          </div>
          <SplitDivider areaRef={surfaceRef} value={splitPct} min={SPLIT_MIN} max={SPLIT_MAX} label={w("timeline.resize_split")} onChange={setSplitPct} />
          {current ? <TimelineInspector caseId={caseId} current={current} here={panelHere} order={order} numbers={numbers} onSelect={select} onClose={close} /> : <TimelineInspectorEmpty />}
        </div>
        </div>
  ) : (
    <Loading />
  );

  return (
    <HighlightProvider>
    <div className="av-page av-page--wide av-page--full av-stack">
      <div className="av-understand-top">
        <div>
          <h2>{w("timeline.title")}</h2>
          <p className="av-muted">{w("timeline.intro")}</p>
        </div>
        <div className="av-understand-top__tools">
          <Button variant="outline" onClick={() => showAs(view === "list" ? "board" : "list")}>
            {w(view === "list" ? "timeline.see_chart" : "timeline.see_list")}
          </Button>
        </div>
      </div>

      <div className="av-calm-card av-story-window" aria-label={w("timeline.window")} role="group">
        <div className="av-story-window__row">
          {spanText && <span className="av-story-window__span">{spanText}</span>}
          {spanUnsure && <DateToCheck />}
          {data && <span className="av-muted">{w("timeline.span_entries", { count: order.length, number: formatNumber(order.length, undefined) })}</span>}
          <span className="av-story-window__menus">
            {c && (
              <Menu key={`s-${status}`} label={w("timeline.filter.status")} trigger={w("timeline.show_menu") + " " + statusWord}>
                <MenuSection>
                  <MenuItem pressed={status === ""} onClick={() => setStatus("")}>{w("timeline.filter.status.all")}</MenuItem>
                  {statusItems.map((it) => (
                    <MenuItem key={it.value} pressed={status === it.value} shortcut={String(it.n)} onClick={() => setStatus(it.value)}>{it.label}</MenuItem>
                  ))}
                </MenuSection>
              </Menu>
            )}
            <Menu key={`q-${questionId}`} label={w("timeline.filter.question")} trigger={w("timeline.question_menu") + " " + questionWord}>
              <MenuSection>
                <MenuItem pressed={questionId === ""} onClick={() => setQuestionId("")}>{w("timeline.filter.question.all")}</MenuItem>
                {(asked.data?.questions ?? []).map((q) => (
                  <MenuItem key={q.id} pressed={questionId === q.id} onClick={() => setQuestionId(q.id)}>{t("ui.qchip", { n: q.number })}</MenuItem>
                ))}
              </MenuSection>
            </Menu>
            <Button variant="quiet" aria-expanded={more} onClick={() => setMore(!more)}>
              {w("timeline.controls_more")}
            </Button>
          </span>
        </div>
        {more && (
          <>
        <SegmentedControl
          label={w("timeline.window")}
          value={windowPreset}
          onChange={(v) => choosePreset(v as WindowPreset)}
          options={[
            { value: "period", label: w("timeline.window.period") },
            { value: "whole", label: w("timeline.window.whole") },
            { value: "last_two", label: w("timeline.window.last_two") },
            { value: "custom", label: w("timeline.window.custom") },
          ]}
        />
        {windowPreset === "custom" && (
          <form className="av-understand-time-window__dates" onSubmit={(e) => e.preventDefault()}>
            <div className="av-field">
              <label className="av-field__label" htmlFor="tl-from">{w("timeline.filter.from")}</label>
              <input id="tl-from" className="av-input" type="date" value={from} onChange={(e) => setFrom(e.target.value)} />
            </div>
            <div className="av-field">
              <label className="av-field__label" htmlFor="tl-to">{w("timeline.filter.to")}</label>
              <input id="tl-to" className="av-input" type="date" value={to} onChange={(e) => setTo(e.target.value)} />
            </div>
          </form>
        )}
        {whole.data && (
          <TimelineRibbon
            data={whole.data}
            from={from}
            to={to}
            onChange={(f, t2) => {
              setWindowPreset("custom");
              setFrom(f);
              setTo(t2);
            }}
          />
        )}
        <Button variant="quiet" aria-expanded={dayOn} onClick={() => switchDay(!dayOn)}>
          {data?.as_seen_title ? w("timeline.as_seen_toggle", { title: seenTitle }) : w("timeline.day_toggle")}
        </Button>
        {dayOn && (
          <div className="av-field">
            <label className="av-field__label" htmlFor="tl-seen">{w("timeline.as_seen_on", { title: seenTitle })}</label>
            <input id="tl-seen" className="av-input" type="date" value={seenOn} onChange={(e) => setSeenOn(e.target.value)} />
            {seenOn && (
              <Button variant="quiet" onClick={() => setSeenOn("")}>
                {w("timeline.as_seen_clear")}
              </Button>
            )}
          </div>
        )}
          </>
        )}
      </div>
      {!more && day && (
        <p className="av-understand-onlychip">
          <span className="av-understand-onlychip__pill">
            {w("timeline.as_seen_on", { title: seenTitle })} {formatDay(day, undefined)}
            <button type="button" className="av-understand-onlychip__clear" aria-label={w("timeline.day_clear")} onClick={() => switchDay(false)}>
              <span aria-hidden="true">×</span>
            </button>
          </span>
        </p>
      )}
      {questionId && numbers[questionId] !== undefined && (
        <p className="av-understand-onlychip">
          <span className="av-understand-onlychip__pill">
            {w("timeline.question_only", { n: numbers[questionId] })}
            <button type="button" className="av-understand-onlychip__clear" aria-label={w("timeline.question_clear")} onClick={() => setQuestionId("")}>
              <span aria-hidden="true">×</span>
            </button>
          </span>
        </p>
      )}

      {found.error ? (
        <LoadError onRetry={found.reload} />
      ) : data?.counts?.total === 0 ? (
        <EmptyRecord caseId={caseId} actions={caseRow.data?.allowed_actions}>{stage}</EmptyRecord>
      ) : (
        stage
      )}
    </div>
    </HighlightProvider>
  );
}
