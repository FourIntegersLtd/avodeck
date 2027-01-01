// Screen 9c, the reading order (decisions 0039 and 0048, when focused review is on for the case): the entries in groups,
// in each one first those to read in full, then those a search raised, then the rest; a way into each entry's page
// (where "I've read this page" is, after the page was opened); and the spot check of the entries with no link found. The
// server sorts and records everything (which group, why, what was read, the draw and its answers); nothing is hidden and
// page order is one tap away. Until a page is read only the names of the searches are shown (rule 3). The answers carry
// ids and page numbers, never the words of a page, and the address carries term ids, never the expert's words (rule 6).
import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { Link, Navigate, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { useCaseFrame } from "../../foundation/lib/caseFrame";
import { errorMessage } from "../../foundation/lib/errors";
import { humanise } from "../../foundation/i18n";
import { formatDay, formatMoment } from "../../foundation/i18n/dates";
import { useResource, type Resource } from "../../foundation/lib/useResource";
import { screenPath } from "../../foundation/lib/screens";
import { useOnCaseChange } from "../../foundation/lib/sse";
import { useFocusChoice } from "../../foundation/lib/focus";
import { api, ApiError, unwrap, type Schemas } from "../../foundation/platform-client";
import { Button, LinkButton, LoadError, Loading, Notice } from "../../foundation/ui";
import { ApplyWords } from "./ApplyWords";
import { count } from "./data";
import { useReadingState } from "./progressive";
import { checkLink, fromCheck, nextEntry, NOT_IN_ORDER, orderLink, PAGE_ORDER, pageLink } from "./entryLinks";
import { GROUPS, isList, listQuery, Why, type ListKey } from "./Why";
import { w, type WordKey } from "./words";

type Entry = Schemas["PileEntry"];
type Spot = Schemas["FocusSpotCheckOut"];
type Pile = Schemas["PileList"];

const LIST_LIMIT = 500; // the most the server gives at once
const SPOT_LIMIT = 20; // a part of the spot check that can be done in one sitting
const WIDE = "(min-width: 960px)"; // where reader.css puts the groups beside the open one

/** Whether the groups have a column of their own. Where the device cannot say, they are taken to. */
function useWide(): boolean {
  return useSyncExternalStore(
    (changed) => {
      const query = window.matchMedia?.(WIDE);
      query?.addEventListener("change", changed);
      return () => query?.removeEventListener("change", changed);
    },
    () => window.matchMedia?.(WIDE).matches ?? true,
  );
}

function EntryHead({ entry, locale }: { entry: Pick<Entry, "kind" | "event_date" | "date_basis" | "first_page" | "last_page">; locale: string | null | undefined }) {
  const { kind, event_date: date, date_basis: basis, first_page: first, last_page: last } = entry;
  return (
    <div className="rd-pile-entry__head">
      <span className="rd-pile-entry__kind">{humanise(kind)}</span>
      {date && <span className="rd-pile-entry__date">{formatDay(date, locale)}</span>}
      {date && basis === "please_check" && <span className="rd-entry__check">{w("transcript.date_unclear")}</span>}
      <span className="rd-pile-entry__pages">{last > first ? w("piles.pages", { first, last }) : w("piles.page", { page: first })}</span>
    </div>
  );
}

function ReadBadge({ read }: { read: boolean }) {
  return (
    <span className={`rd-pile-entry__read${read ? "" : " rd-pile-entry__read--not"}`}>
      {read && (
        <svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true" focusable="false" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round">
          <path d="M5 13l4 4L19 7" />
        </svg>
      )}
      {w(read ? "piles.is_read" : "piles.not_read")}
    </span>
  );
}

const rowClass = (read: boolean) => `rd-pile-entry${read ? " rd-pile-entry--read" : ""}`;

/** `next`: the first unread entry of the list, which gets the main button. */
function EntryRow({
  caseId,
  entry,
  terms,
  locale,
  next,
}: {
  caseId: string;
  entry: Entry;
  terms: Pile["terms"];
  locale: string | null | undefined;
  next: boolean;
}) {
  const names = [...new Set(entry.matched.map((m) => terms.find((x) => x.id === m.term_id)?.term).filter((n): n is string => !!n))];
  return (
    <li>
      <article className={rowClass(entry.read)} aria-label={w("piles.entry_label", { page: entry.first_page })}>
        <EntryHead entry={entry} locale={locale} />
        {entry.core && entry.core_reason && <p className="rd-pile-entry__core">{w(`piles.core_${entry.core_reason}`)}</p>}
        {names.length > 0 && (
          <ul className="rd-chips">
            {names.map((n) => (
              <li key={n} className="rd-chip">
                {n}
              </li>
            ))}
          </ul>
        )}
        <Why entry={entry} terms={terms} list />
        <div className="rd-pile-entry__actions">
          <LinkButton variant={next ? "primary" : "outline"} to={pageLink(caseId, entry)}>
            {w("piles.read_page", { page: entry.first_page })}
          </LinkButton>
          <ReadBadge read={entry.read} />
        </div>
      </article>
    </li>
  );
}

type Part = { key: "full" | "raised" | "rest"; entries: Entry[] };

/** The entries under a heading each time what they are changes: to read in full, raised by a search, or the rest. They
 * stay in the order the server sent them. In the list of what must be read in full (`core`) the group's own heading
 * names that part, so it has none of its own. */
function Parts({ caseId, entries, terms, locale, core }: { caseId: string; entries: Entry[]; terms: Pile["terms"]; locale: string | null | undefined; core: boolean }) {
  const parts: Part[] = [];
  for (const entry of entries) {
    const key = entry.core ? "full" : entry.routes.length > 0 ? "raised" : "rest";
    const last = parts[parts.length - 1];
    if (last?.key === key) last.entries.push(entry);
    else parts.push({ key, entries: [entry] });
  }
  const unread = entries.find((e) => !e.read)?.id;
  return parts.map((p, i) => {
    const headed = !(core && p.key === "full");
    return (
      <section key={i} className={`rd-part rd-part--${p.key}`} aria-labelledby={headed ? `rd-part-${i}` : "rd-group"}>
        {headed && <h3 id={`rd-part-${i}`}>{w(`piles.part_${p.key}`)}</h3>}
        {p.key !== "rest" && <p>{w(`piles.part_${p.key}_lead`)}</p>}
        <ul className="rd-pile-list">
          {p.entries.map((e) => (
            <EntryRow key={e.id} caseId={caseId} entry={e} terms={terms} locale={locale} next={e.id === unread} />
          ))}
        </ul>
      </section>
    );
  });
}

/** Words we had ticked for the expert and unticked: the list still rests on them until the issues are confirmed again. */
function Unticked({ caseId, words }: { caseId: string; words: number }) {
  const issues = screenPath("issues", { caseId });
  if (words === 0) return null;
  return (
    <Notice tone="amber">
      <p>{w("piles.unticked", { count: words })}</p>
      {issues && (
        <LinkButton variant="outline" to={issues}>
          {w("piles.unticked_link")}
        </LinkButton>
      )}
    </Notice>
  );
}

/** The way on when there is no order and none is being made: a confirm on the issues starts the sort, also once more after one that failed. */
function ToIssues({ caseId, status }: { caseId: string; status: Pile["status"] }) {
  const issues = screenPath("issues", { caseId });
  return (
    <>
      {status !== "none" && <p>{w(status === "failed" ? "piles.sort_retry" : "piles.sort_idle")}</p>}
      {issues && (
        <LinkButton variant="outline" to={issues}>
          {w(status === "none" ? "piles.to_issues" : "piles.unticked_link")}
        </LinkButton>
      )}
    </>
  );
}

/** Every search there is, in the order they are named to the expert. */
const SEARCHES = ["words", "codes", "meaning", "rules", "ai_read"] as const;

/** What stays of the block below when the window's width moves it, which draws it anew: what the expert chose to see
 * of it (kept only while what needs seeing is as it was when they chose), and whether focus was in it. */
type Kept = { chosen: { attention: boolean; open: boolean } | null; choose: (chosen: { attention: boolean; open: boolean }) => void; focused: { current: boolean } };

/** How each search went, one line each. While nothing is recorded for one it is still running, unless the sort stopped.
 * One the server does not list was not part of this sort: it is switched off, and is said to be. */
function Searches({ searches, kept, status, locale }: { searches: Resource<Schemas["FocusSearchesOut"] | null>; kept: Kept; status: Pile["status"]; locale: string | null | undefined }) {
  const { data, error } = searches;
  const summary = useRef<HTMLElement>(null);
  const { focused } = kept;
  const drawnNow = !!data && data.searches.length > 0;
  useLayoutEffect(() => {
    const node = summary.current; // all of the block that takes focus
    if (!node) return;
    if (focused.current) node.focus();
    focused.current = false;
    return () => {
      focused.current = document.activeElement === node; // read while it is still in the page
    };
  }, [focused, drawnNow]);
  const stopped = status === "failed" || status === "idle";
  if (error) return <p className="rd-note">{w("piles.searches_problem")}</p>;
  if (!data || data.searches.length === 0) return null;
  const moved = data.moved; // left out when there is no earlier sort
  const movedCount = moved ? moved.earlier + moved.later : 0;
  // Said apart from the moves: the total of "Must read in full" is on the screen too, and an entry in it has a group as well.
  const others = moved ? ([["piles.core_joined", moved.core_joined ?? 0], ["piles.core_left", moved.core_left ?? 0], ["piles.sort_added", moved.added ?? 0]] as const).filter(([, n]) => n > 0) : [];
  const statusOf = (route: (typeof SEARCHES)[number]) => data.searches.find((s) => s.route === route)?.status ?? "off";
  const outcome = (route: (typeof SEARCHES)[number]) => {
    const found = statusOf(route);
    return w(`piles.search_${found === "not_finished" && !stopped ? "running" : found}`);
  };
  // Folded away only when there is nothing the expert needs to see.
  const attention = stopped || status === "partial" || movedCount > 0 || others.length > 0 || SEARCHES.some((route) => ["partial", "failed", "not_finished"].includes(statusOf(route)));
  return (
    <section className="rd-searches" aria-labelledby="rd-searches">
      <details open={kept.chosen?.attention === attention ? kept.chosen.open : attention} onToggle={(e) => kept.choose({ attention, open: e.currentTarget.open })}>
        <summary ref={summary}>
          <h2 id="rd-searches">{w("piles.searches")}</h2>
        </summary>
        <ul aria-labelledby="rd-searches">
          {SEARCHES.map((route) => (
            <li key={route}>{w("piles.why_detail", { search: w(`piles.route_${route}`), detail: outcome(route) })}</li>
          ))}
        </ul>
        {moved && movedCount > 0 && <p>{w("piles.moved", { count: movedCount, earlier: count(moved.earlier, locale), later: count(moved.later, locale) })}</p>}
        {others.map(([key, n]) => (
          <p key={key}>{w(key, { count: n })}</p>
        ))}
        {moved && movedCount === 0 && others.length === 0 && <p>{w("piles.moved_none")}</p>}
      </details>
    </section>
  );
}

/** Since when the records are being sorted: a time the server recorded, never a guess at how long is left. When it
 * cannot be loaded nothing is added to the wait. */
function SortSince({ caseId, changed, locale }: { caseId: string; changed: number; locale: string | null | undefined }) {
  const { data } = useResource(() => unwrap(api.GET("/v1/cases/{case_id}/process", { params: { path: { case_id: caseId } } })), [caseId, changed]);
  const sort = data?.sort;
  if (!sort) return null;
  return <p>{w(sort.started_at ? "piles.sort_started" : "piles.sort_waiting", { when: formatMoment(sort.started_at ?? sort.queued_at, locale) })}</p>;
}

type Message = { tone: "error" | "success"; text: string; addIssue?: boolean };

function SpotCheck({
  caseId,
  locale,
  changed,
  canAnswer,
  onApplied,
}: {
  caseId: string;
  locale: string | null | undefined;
  changed: number;
  canAnswer: boolean;
  onApplied: () => void;
}) {
  const [params] = useSearchParams();
  const asked = params.get("from") ?? "";
  const cursor = /^\d{1,6}$/.test(asked) ? Number(asked) : 0;
  const path = { case_id: caseId };
  const query = { cursor, limit: SPOT_LIMIT };
  const spot = useResource(() => unwrap(api.GET("/v1/cases/{case_id}/focus/spot-check", { params: { path, query } })), [caseId, changed, cursor]);
  const [mine, setMine] = useState<Spot | null>(null);
  const [offer, setOffer] = useState(false);
  const [word, setWord] = useState("");
  const [message, setMessage] = useState<Message | null>(null);
  const [pending, setPending] = useState(false); // one step at a time: a second tap while one is saving does nothing
  const [refused, setRefused] = useState(0); // how often the issues had changed when the words were to be used
  useEffect(() => setMine(null), [changed, cursor]);
  const view = mine ?? spot.data;
  if (!view) return spot.error ? <LoadError onRetry={spot.reload} /> : <Loading inline />;

  /** Runs one step. A refusal is said in plain words; when something changed meanwhile the latest is loaded. */
  async function run(step: () => Promise<void>, own: Record<string, string>) {
    if (pending) return;
    setPending(true);
    setMessage(null);
    try {
      await step();
    } catch (error) {
      const addIssue = error instanceof ApiError && error.code === "no_issues";
      setMessage({ tone: "error", text: errorMessage(error, { conflict: "reader.piles.changed", ...own }), addIssue });
      if (error instanceof ApiError && error.code === "conflict") {
        setMine(null);
        spot.reload();
      }
      if (error instanceof ApiError && error.code === "focus_changed") setRefused((n) => n + 1);
    } finally {
      setPending(false);
    }
  }
  const draw = () =>
    run(async () => setMine(await unwrap(api.POST("/v1/cases/{case_id}/focus/spot-check", { params: { path, query } }))), {
      not_ready: "reader.piles.spot_not_ready",
    });
  const answer = (entry: Schemas["SpotEntry"], value: "relevant" | "not_relevant") =>
    run(
      async () => {
        const out = await unwrap(
          api.PUT("/v1/cases/{case_id}/focus/spot-check/answers/{entry_id}", { params: { path: { ...path, entry_id: entry.id }, query }, body: { answer: value } }),
        );
        setMine(out);
        if (out.offer_add_word) setOffer(true);
      },
      { not_read: "reader.piles.spot_read_first" },
    );
  const add = (current: Spot) =>
    run(
      async () => {
        const out = await unwrap(api.POST("/v1/cases/{case_id}/focus/spot-check/add-word", { params: { path }, body: { term: word.trim() } }));
        setMine({ ...current, waiting_words: out.waiting_words });
        setMessage({ tone: "success", text: w("piles.add_done") });
        setWord("");
      },
      { not_available: "reader.piles.add_unavailable", invalid: "reader.piles.add_invalid" },
    );
  const applyWords = (seen: string) =>
    run(
      async () => {
        await unwrap(api.POST("/v1/cases/{case_id}/focus/spot-check/apply-words", { params: { path }, body: { seen } }));
        setOffer(false);
        setMessage({ tone: "success", text: w("piles.use_done") });
        onApplied();
      },
      { focus_changed: "reader.piles.use_changed", not_finished: "reader.piles.use_not_finished", no_words: "reader.piles.use_no_words", no_issues: "reader.piles.use_no_issues", not_available: "reader.piles.use_unavailable" },
    );

  const issues = screenPath("issues", { caseId });
  const words: string[] = view.waiting_words ?? []; // none are sent before the draw they are kept with
  return (
    <section className="rd-spot" aria-labelledby="rd-spot-heading">
      <h2 id="rd-spot-heading">{w("piles.spot_heading")}</h2>
      <p>{w("piles.spot_lead", { size: count(view.sample_size, locale) })}</p>
      {message && (
        <Notice tone={message.tone}>
          <p>{message.text}</p>
          {message.addIssue && issues && (
            <LinkButton variant="outline" to={issues}>
              {w("piles.use_add_issue")}
            </LinkButton>
          )}
        </Notice>
      )}
      {!view.drawn && canAnswer && (
        <Button disabled={pending} onClick={draw}>
          {w("piles.spot_show")}
        </Button>
      )}
      {view.drawn && (
        <>
          <p className="rd-spot__progress">
            {view.drawn_size > 0
              ? w("piles.spot_progress", { answered: count(view.answered_count, locale), total: count(view.drawn_size, locale) })
              : w("piles.spot_none")}
          </p>
          {view.answered && view.drawn_size > 0 && <Notice tone="success">{w("piles.spot_done")}</Notice>}
        </>
      )}
      {words.length > 0 && (
        <div className="rd-spot__words">
          <h3 id="rd-spot-words">{w("piles.found_words")}</h3>
          <ul className="rd-chips" aria-labelledby="rd-spot-words">
            {words.map((x) => (
              <li key={x} className="rd-chip">
                {x}
              </li>
            ))}
          </ul>
          <p>{w("piles.found_everywhere")}</p>
          {!view.answered ? (
            <p>{w("piles.found_wait")}</p>
          ) : (
            canAnswer && <ApplyWords caseId={caseId} locale={locale} changed={`${changed}-${refused}`} pending={pending} onUse={(seen) => void applyWords(seen)} />
          )}
        </div>
      )}
      {canAnswer && (offer || words.length > 0) && (
        <form
          className="rd-spot__add"
          onSubmit={(e) => {
            e.preventDefault();
            if (word.trim()) void add(view);
          }}
        >
          <p>{w("piles.add_lead")}</p>
          <label className="rd-spot__label">
            {w("piles.add_label")}
            <input className="rd-spot__input" value={word} maxLength={60} onChange={(e) => setWord(e.target.value)} />
          </label>
          <Button variant="outline" type="submit" disabled={pending || !word.trim()}>
            {w("piles.add_button")}
          </Button>
        </form>
      )}
      {view.entries.length > 0 && (
        <ul className="rd-pile-list">
          {view.entries.map((e) => (
            <li key={e.id}>
              <article className={rowClass(e.read)} aria-label={w("piles.entry_label", { page: e.first_page })}>
                <EntryHead entry={e} locale={locale} />
                <div className="rd-pile-entry__actions">
                  <LinkButton variant="outline" to={pageLink(caseId, e)} state={fromCheck(cursor)}>
                    {w("piles.read_page", { page: e.first_page })}
                  </LinkButton>
                  {e.answer ? (
                    <span className="rd-pile-entry__read">{w(e.answer === "relevant" ? "piles.spot_said_matters" : "piles.spot_said_not")}</span>
                  ) : !canAnswer ? null : !e.read ? (
                    <span className="rd-pile-entry__read rd-pile-entry__read--not">{w("piles.spot_read_first")}</span>
                  ) : (
                    <>
                      <Button variant="outline" disabled={pending} onClick={() => answer(e, "relevant")}>
                        {w("piles.spot_matters")}
                      </Button>
                      <Button variant="outline" disabled={pending} onClick={() => answer(e, "not_relevant")}>
                        {w("piles.spot_not")}
                      </Button>
                    </>
                  )}
                </div>
              </article>
            </li>
          ))}
        </ul>
      )}
      {view.drawn && (cursor > 0 || typeof view.next_cursor === "number") && (
        <nav className="rd-spot__parts" aria-label={w("piles.spot_parts")}>
          {cursor > 0 && (
            <LinkButton variant="outline" to={checkLink(caseId, Math.max(0, cursor - SPOT_LIMIT))}>
              {w("piles.spot_previous")}
            </LinkButton>
          )}
          {typeof view.next_cursor === "number" && (
            <LinkButton variant="outline" to={checkLink(caseId, view.next_cursor)}>
              {w("piles.spot_next")}
            </LinkButton>
          )}
        </nav>
      )}
    </section>
  );
}

/** The address this screen had before: the same group and the same part of the check, under the address it has now. */
export function OldAddress() {
  const { item } = useCaseFrame();
  const [params] = useSearchParams();
  const state: unknown = useLocation().state;
  const query = new URLSearchParams([...params].map(([key, value]) => [key === "pile" ? "group" : key, value]));
  return <Navigate to={{ pathname: orderLink(item.id), search: query.toString() }} state={state} replace />;
}

export function Piles() {
  const { item, pack } = useCaseFrame();
  const caseId = item.id;
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const address = params.get("group");
  const asked = isList(address) ? address : null;
  const choice = useFocusChoice(caseId); // the staff flag and the expert's choice for the case, resolved by the server
  const on = choice.data?.on === true;
  const entriesOf = (list: ListKey, cursor?: number) =>
    unwrap(api.GET("/v1/cases/{case_id}/entries", { params: { path: { case_id: caseId }, query: { ...listQuery(list), ...(cursor === undefined ? {} : { cursor }), limit: LIST_LIMIT } } }));
  // What must be read in full opens first, when there is any. Every group says how much of it is read.
  const core = useResource(() => entriesOf("core"), [caseId]);
  const coreTotal = core.data?.core_total ?? 0;
  const pile: ListKey | null = asked ?? (core.data ? (coreTotal > 0 ? "core" : "match") : null);
  // A group's answer says which group it is for: the last one is still here while the next one loads.
  const group = useResource(async () => (pile && pile !== "core" ? { pile, list: await entriesOf(pile) } : null), [caseId, pile]);
  const current = pile === null || pile === "core" ? core.data : group.data?.pile === pile ? group.data.list : undefined;
  const source = pile === null || pile === "core" ? core : group;
  const shownPile = useRef(pile);
  shownPile.current = pile;
  const wide = useWide();
  const [changed, setChanged] = useState(0);
  const [chosen, choose] = useState<Kept["chosen"]>(null);
  const focused = useRef(false);
  // Held here, not in the block, so that moving it asks for nothing again and resets nothing.
  const searched = useResource(async () => (on ? unwrap(api.GET("/v1/cases/{case_id}/focus/searches", { params: { path: { case_id: caseId } } })) : null), [caseId, changed, on]);
  const [more, setMore] = useState<{ entries: Entry[]; next: number | null } | null>(null);
  const [moreProblem, setMoreProblem] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const [startMessage, setStartMessage] = useState<{ tone: "error" | "info"; text: string } | null>(null);
  useEffect(() => {
    setMore(null);
    setMoreProblem(null);
  }, [current]);
  const reload = () => {
    core.reload();
    if (pile !== "core") group.reload();
    setChanged((n) => n + 1);
  };
  useOnCaseChange(on ? caseId : null, reload);
  const states = useReadingState(caseId);
  // Pages not processed yet have nothing to sort: they sit here, so that nothing is out of reach (ADR 0050).
  const unsorted = (states.data?.pages ?? []).filter((p) => p.state !== "extracted" && p.state !== "checked");

  if (!choice.data) return choice.error ? <Navigate to={`/cases/${caseId}/read`} replace /> : <Loading />;
  if (!on) return <Navigate to={`/cases/${caseId}/read`} replace />;
  // What belongs to no one group (the counts, how the sort stands) stays on screen while another group loads.
  const data: Pile | undefined = current ?? group.data?.list ?? core.data;
  // Always there, even when the list cannot be loaded: the Read step opens here, and page order must stay within reach.
  const pageOrder = (
    <LinkButton variant="outline" to={`/cases/${caseId}/read`} state={PAGE_ORDER}>
      {w("piles.page_order")}
    </LinkButton>
  );
  // One shape whether loaded or not, so the link to page order stays the same element as buttons come in around it.
  const header = (before?: ReactNode, after?: ReactNode) => (
    <>
      <h1>{w("piles.heading")}</h1>
      <div className="rd-piles__start">
        {before}
        {pageOrder}
        {after}
      </div>
    </>
  );
  if (!data || !pile) {
    return (
      <div className="rd-piles">
        {header()}
        {source.error ? <LoadError onRetry={source.reload} /> : <Loading />}
      </div>
    );
  }

  const entries = [...(current?.entries ?? []), ...(more?.entries ?? [])];
  const next = more ? more.next : (current?.next_cursor ?? null);
  const locale = pack.locale;
  const canSpotCheck = item.allowed_actions.includes("focus.spot_check");
  const visible = GROUPS.filter((p) => p !== "unsorted" || (data.counts.unsorted ?? 0) > 0 || p === pile);

  async function showMore() {
    if (next === null || !pile) return;
    setMoreProblem(null);
    try {
      const page = await entriesOf(pile, next);
      if (shownPile.current !== pile) return; // another group was opened meanwhile
      setMore({ entries: [...(more?.entries ?? []), ...page.entries], next: page.next_cursor });
    } catch (error) {
      if (shownPile.current === pile) setMoreProblem(errorMessage(error));
    }
  }
  /** Opens the first entry not read yet, in the order shown. */
  async function start() {
    if (starting) return;
    setStarting(true);
    setStartMessage(null);
    try {
      const next = await nextEntry(caseId);
      if ("to" in next) return navigate(next.to);
      setStartMessage({ tone: "info", text: w(next.say) });
      if (!next.ordered) reload(); // the sort began again since this list was shown
    } catch (error) {
      setStartMessage({ tone: "error", text: errorMessage(error) });
    } finally {
      setStarting(false);
    }
  }
  const total = Object.values(data.counts).reduce((sum, n) => sum + n, 0);
  const totals = { count: total, total: count(total, locale), core: count(coreTotal, locale), first: w("piles.group_match") };
  const notice = NOT_IN_ORDER[data.status];

  const searches = <Searches searches={searched} kept={{ chosen, choose, focused }} status={data.status} locale={locale} />;
  const coreProgress = core.data ? w("piles.core_progress", { read: count(core.data.core_read, locale), total: count(coreTotal, locale) }) : null;
  // How far through the open group. What must be read in full has the server's own figures; another group is counted
  // only when all of it is here, else its total is said.
  const groupTotal = data.counts[pile as keyof Pile["counts"]] ?? 0;
  const groupProgress =
    pile === "core"
      ? coreTotal > 0 && coreProgress
      : next !== null
        ? w("piles.group_total", { count: groupTotal, total: count(groupTotal, locale) })
        : entries.length > 0 && w("piles.core_progress", { read: count(entries.filter((e) => e.read).length, locale), total: count(entries.length, locale) });
  const extras = (
    <>
      <p className="rd-piles__total">{w(coreTotal > 0 ? "piles.total_core" : "piles.total", totals)}</p>
      {searches}
    </>
  );
  const tab = (key: ListKey, name: string, badge: string | null) => (
    <li key={key}>
      <Link className="rd-pile-tab" to={orderLink(caseId, key)} aria-current={key === pile ? "page" : undefined}>
        <span>{name}</span> {badge !== null && <span className="rd-pile-tab__count">{badge}</span>}
      </Link>
    </li>
  );

  return (
    <div className="rd-piles">
      {header(
        !notice && pile !== "none" && (
          <Button disabled={starting} onClick={() => void start()}>
            {w("piles.start")}
          </Button>
        ),
        !notice && pile !== "none" && canSpotCheck && (data.counts.none ?? 0) > 0 && (
          <LinkButton variant="outline" to={checkLink(caseId, 0)}>
            {w("piles.spot_heading")}
          </LinkButton>
        ),
      )}
      {!notice && startMessage && <Notice tone={startMessage.tone}>{startMessage.text}</Notice>}
      {!notice && <p className="rd-piles__lead">{w("piles.lead")}</p>}
      {unsorted.length > 0 && (
        <section className="rd-unsorted" aria-labelledby="rd-unsorted">
          <h2 id="rd-unsorted">{w("state.unsorted")}</h2>
          <ul>
            {unsorted.map((p) => (
              <li key={p.page_no}>
                <Link className="av-text-link" to={`/cases/${caseId}/read/${p.page_no}`}>
                  {w("state.unsorted_page", { page: p.page_no })}
                </Link>
              </li>
            ))}
          </ul>
        </section>
      )}
      <Unticked caseId={caseId} words={data.unticked_for_you ?? 0 /* left out by the server when there are none */} />
      {notice ? (
        <>
          <Notice tone={data.status === "failed" ? "amber" : "info"}>
            <p>{w(notice)}</p>
            {data.status === "scoring" ? <SortSince caseId={caseId} changed={changed} locale={locale} /> : <ToIssues caseId={caseId} status={data.status} />}
          </Notice>
          {searches}
        </>
      ) : (
        <>
          {data.updating && <Notice tone="info">{w("piles.updating")}</Notice>}
          {data.status === "partial" && <Notice tone="amber">{w("piles.partial")}</Notice>}
          <div className="rd-piles__cols">
            <div className="rd-piles__side">
              <nav aria-label={w("piles.groups")}>
                <ul className="rd-piles__groups">
                  {/* When it is the open one its heading says how much is read. */}
                  {tab("core", w("piles.group_core"), pile === "core" ? null : coreProgress)}
                  {visible.map((p) => tab(p, w(`piles.group_${p}` as WordKey), count(data.counts[p] ?? 0, locale)))}
                </ul>
              </nav>
              {wide && extras}
            </div>
            <div className="rd-piles__main">
              {pile === "none" && <SpotCheck caseId={caseId} locale={locale} changed={changed} canAnswer={canSpotCheck} onApplied={reload} />}
              {!current ? (
                source.error ? <LoadError onRetry={source.reload} /> : <Loading inline />
              ) : (
                <>
                  <div className="rd-piles__group">
                    <h2 id="rd-group">{w(`piles.group_${pile}` as WordKey)}</h2>
                    {groupProgress && <p>{groupProgress}</p>}
                  </div>
                  {entries.length === 0 ? (
                    <p className="rd-note">{w("piles.empty")}</p>
                  ) : (
                    <Parts caseId={caseId} entries={entries} terms={current.terms} locale={locale} core={pile === "core"} />
                  )}
                  {moreProblem && <Notice tone="error">{moreProblem}</Notice>}
                  {next !== null && (
                    <>
                      <p>{w(pile === "core" ? "piles.more_core" : "piles.more_waiting")}</p>
                      <Button variant="outline" onClick={showMore}>
                        {w("piles.more")}
                      </Button>
                    </>
                  )}
                </>
              )}
              {pile === "unreadable" && (
                <LinkButton variant="outline" to={`/cases/${caseId}/read/couldnt-read`}>
                  {w("piles.couldnt_read_flow")}
                </LinkButton>
              )}
            </div>
            {/* Below the entries on a narrow window, in the order it is read as well as seen. */}
            {!wide && <div className="rd-piles__after">{extras}</div>}
          </div>
        </>
      )}
    </div>
  );
}
