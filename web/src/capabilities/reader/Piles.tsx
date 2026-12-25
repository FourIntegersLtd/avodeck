// Screen 9c, the reading order (decisions 0039 and 0048, when focused review is on for the case): the entries in groups,
// in each one first those to read in full, then those a search raised, then the rest; a way into each entry's page
// (where "I've read this page" is, after the page was opened); and the spot check of the entries with no link found. The
// server sorts and records everything (which group, why, what was read, the draw and its answers); nothing is hidden and
// page order is one tap away. Until a page is read only the names of the searches are shown (rule 3). The answers carry
// ids and page numbers, never the words of a page, and the address carries term ids, never the expert's words (rule 6).
import { useEffect, useState } from "react";
import { Link, Navigate, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { useCaseFrame } from "../../foundation/lib/caseFrame";
import { errorMessage } from "../../foundation/lib/errors";
import { humanise } from "../../foundation/i18n";
import { formatDay, formatMoment } from "../../foundation/i18n/dates";
import { useResource } from "../../foundation/lib/useResource";
import { screenPath } from "../../foundation/lib/screens";
import { useOnCaseChange } from "../../foundation/lib/sse";
import { useFocusChoice } from "../../foundation/lib/focus";
import { api, ApiError, unwrap, type Schemas } from "../../foundation/platform-client";
import { Button, LinkButton, LoadError, Loading, Notice } from "../../foundation/ui";
import { ApplyWords } from "./ApplyWords";
import { count } from "./data";
import { checkLink, fromCheck, nextEntry, NOT_IN_ORDER, orderLink, PAGE_ORDER, pageLink } from "./entryLinks";
import { GROUPS, isList, listQuery, Why, type ListKey } from "./Why";
import { w, type WordKey } from "./words";

type Entry = Schemas["PileEntry"];
type Spot = Schemas["FocusSpotCheckOut"];
type Pile = Schemas["PileList"];

const LIST_LIMIT = 500; // the most the server gives at once
const SPOT_LIMIT = 20; // a part of the spot check that can be done in one sitting

function EntryHead({ kind, date, basis, locale }: { kind: string; date: string | null; basis: string | null | undefined; locale: string | null | undefined }) {
  return (
    <div className="rd-pile-entry__head">
      <span className="rd-pile-entry__kind">{humanise(kind)}</span>
      {date && <span className="rd-pile-entry__date">{formatDay(date, locale)}</span>}
      {date && basis === "please_check" && <span className="rd-entry__check">{w("transcript.date_unclear")}</span>}
    </div>
  );
}

function EntryRow({
  caseId,
  entry,
  terms,
  locale,
}: {
  caseId: string;
  entry: Entry;
  terms: Pile["terms"];
  locale: string | null | undefined;
}) {
  const names = [...new Set(entry.matched.map((m) => terms.find((x) => x.id === m.term_id)?.term).filter((n): n is string => !!n))];
  return (
    <li>
      <article className="rd-pile-entry" aria-label={w("piles.entry_label", { page: entry.first_page })}>
        <EntryHead kind={entry.kind} date={entry.event_date} basis={entry.date_basis} locale={locale} />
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
          <LinkButton variant="secondary" to={pageLink(caseId, entry)}>
            {w("piles.read_page", { page: entry.first_page })}
          </LinkButton>
          <span className={`rd-pile-entry__read${entry.read ? "" : " rd-pile-entry__read--not"}`}>{w(entry.read ? "piles.is_read" : "piles.not_read")}</span>
        </div>
      </article>
    </li>
  );
}

type Part = { key: "full" | "raised" | "rest"; entries: Entry[] };

/** The entries under a heading each time what they are changes: to read in full, raised by a search, or the rest. They
 * stay in the order the server sent them. */
function Parts({ caseId, entries, terms, locale }: { caseId: string; entries: Entry[]; terms: Pile["terms"]; locale: string | null | undefined }) {
  const parts: Part[] = [];
  for (const entry of entries) {
    const key = entry.core ? "full" : entry.routes.length > 0 ? "raised" : "rest";
    const last = parts[parts.length - 1];
    if (last?.key === key) last.entries.push(entry);
    else parts.push({ key, entries: [entry] });
  }
  return parts.map((p, i) => (
    <section key={i} className={`rd-part rd-part--${p.key}`} aria-labelledby={`rd-part-${i}`}>
      <h2 id={`rd-part-${i}`}>{w(`piles.part_${p.key}`)}</h2>
      {p.key !== "rest" && <p>{w(`piles.part_${p.key}_lead`)}</p>}
      <ul className="rd-pile-list">
        {p.entries.map((e) => (
          <EntryRow key={e.id} caseId={caseId} entry={e} terms={terms} locale={locale} />
        ))}
      </ul>
    </section>
  ));
}

/** Words we had ticked for the expert and unticked: the list still rests on them until the issues are confirmed again. */
function Unticked({ caseId, words }: { caseId: string; words: number }) {
  const issues = screenPath("issues", { caseId });
  if (words === 0) return null;
  return (
    <Notice tone="amber">
      <p>{w("piles.unticked", { count: words })}</p>
      {issues && (
        <LinkButton variant="secondary" to={issues}>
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
        <LinkButton variant="secondary" to={issues}>
          {w(status === "none" ? "piles.to_issues" : "piles.unticked_link")}
        </LinkButton>
      )}
    </>
  );
}

/** Every search there is, in the order they are named to the expert. */
const SEARCHES = ["words", "codes", "meaning", "rules", "ai_read"] as const;

/** How each search went, one line each. While nothing is recorded for one it is still running, unless the sort stopped.
 * One the server does not list was not part of this sort: it is switched off, and is said to be. */
function Searches({ caseId, changed, stopped, locale }: { caseId: string; changed: number; stopped: boolean; locale: string | null | undefined }) {
  const { data, error } = useResource(() => unwrap(api.GET("/v1/cases/{case_id}/focus/searches", { params: { path: { case_id: caseId } } })), [caseId, changed]);
  if (error) return <p className="rd-note">{w("piles.searches_problem")}</p>;
  if (!data || data.searches.length === 0) return null;
  const moved = data.moved; // left out when there is no earlier sort
  const movedCount = moved ? moved.earlier + moved.later : 0;
  // Said apart from the moves: the total of "Must read in full" is on the screen too, and an entry in it has a group as well.
  const others = moved ? ([["piles.core_joined", moved.core_joined ?? 0], ["piles.core_left", moved.core_left ?? 0], ["piles.sort_added", moved.added ?? 0]] as const).filter(([, n]) => n > 0) : [];
  const outcome = (route: (typeof SEARCHES)[number]) => {
    const status = data.searches.find((s) => s.route === route)?.status ?? "off";
    return w(`piles.search_${status === "not_finished" && !stopped ? "running" : status}`);
  };
  return (
    <section className="rd-searches" aria-labelledby="rd-searches">
      <h2 id="rd-searches">{w("piles.searches")}</h2>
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
            <LinkButton variant="secondary" to={issues}>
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
          <Button variant="secondary" type="submit" disabled={pending || !word.trim()}>
            {w("piles.add_button")}
          </Button>
        </form>
      )}
      {view.entries.length > 0 && (
        <ul className="rd-pile-list">
          {view.entries.map((e) => (
            <li key={e.id}>
              <article className="rd-pile-entry" aria-label={w("piles.entry_label", { page: e.first_page })}>
                <EntryHead kind={e.kind} date={e.event_date} basis={e.date_basis} locale={locale} />
                <div className="rd-pile-entry__actions">
                  <LinkButton variant="secondary" to={pageLink(caseId, e)} state={fromCheck(cursor)}>
                    {w("piles.read_page", { page: e.first_page })}
                  </LinkButton>
                  {e.answer ? (
                    <span className="rd-pile-entry__read">{w(e.answer === "relevant" ? "piles.spot_said_matters" : "piles.spot_said_not")}</span>
                  ) : !canAnswer ? null : !e.read ? (
                    <span className="rd-pile-entry__read rd-pile-entry__read--not">{w("piles.spot_read_first")}</span>
                  ) : (
                    <>
                      <Button variant="secondary" disabled={pending} onClick={() => answer(e, "relevant")}>
                        {w("piles.spot_matters")}
                      </Button>
                      <Button variant="secondary" disabled={pending} onClick={() => answer(e, "not_relevant")}>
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
            <LinkButton variant="secondary" to={checkLink(caseId, Math.max(0, cursor - SPOT_LIMIT))}>
              {w("piles.spot_previous")}
            </LinkButton>
          )}
          {typeof view.next_cursor === "number" && (
            <LinkButton variant="secondary" to={checkLink(caseId, view.next_cursor)}>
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
  const group = useResource(() => (pile && pile !== "core" ? entriesOf(pile) : Promise.resolve(null)), [caseId, pile]);
  const list = pile === null || pile === "core" ? core : group;
  const [more, setMore] = useState<{ entries: Entry[]; next: number | null } | null>(null);
  const [changed, setChanged] = useState(0);
  const [moreProblem, setMoreProblem] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const [startMessage, setStartMessage] = useState<{ tone: "error" | "info"; text: string } | null>(null);
  useEffect(() => {
    setMore(null);
    setMoreProblem(null);
  }, [list.data]);
  const reload = () => {
    core.reload();
    if (pile !== "core") group.reload();
    setChanged((n) => n + 1);
  };
  useOnCaseChange(on ? caseId : null, reload);

  if (!choice.data) return choice.error ? <Navigate to={`/cases/${caseId}/read`} replace /> : <Loading />;
  if (!on) return <Navigate to={`/cases/${caseId}/read`} replace />;
  const data: Pile | null | undefined = list.data;
  // Always there, even when the list cannot be loaded: the Read step opens here, and page order must stay within reach.
  const bar = (
    <div className="rd-piles__bar">
      <h1>{w("piles.heading")}</h1>
      <LinkButton variant="secondary" to={`/cases/${caseId}/read`} state={PAGE_ORDER}>
        {w("piles.page_order")}
      </LinkButton>
    </div>
  );
  if (!data || !pile) {
    return (
      <div className="rd-piles">
        {bar}
        {list.error ? <LoadError onRetry={list.reload} /> : <Loading />}
      </div>
    );
  }

  const entries = [...data.entries, ...(more?.entries ?? [])];
  const next = more ? more.next : data.next_cursor;
  const locale = pack.locale;
  const canSpotCheck = item.allowed_actions.includes("focus.spot_check");
  const visible = GROUPS.filter((p) => p !== "unsorted" || (data.counts.unsorted ?? 0) > 0 || p === pile);

  async function showMore() {
    if (next === null || !pile) return;
    setMoreProblem(null);
    try {
      const page = await entriesOf(pile, next);
      setMore({ entries: [...(more?.entries ?? []), ...page.entries], next: page.next_cursor });
    } catch (error) {
      setMoreProblem(errorMessage(error));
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
  const totals = { total: count(total, locale), core: count(coreTotal, locale), first: w("piles.group_match") };
  const notice = NOT_IN_ORDER[data.status];

  return (
    <div className="rd-piles">
      {bar}
      <Unticked caseId={caseId} words={data.unticked_for_you ?? 0 /* left out by the server when there are none */} />
      {!notice && <p className="rd-piles__lead">{w("piles.lead")}</p>}
      <Searches caseId={caseId} changed={changed} stopped={data.status === "failed" || data.status === "idle"} locale={locale} />
      {notice ? (
        <Notice tone={data.status === "failed" ? "amber" : "info"}>
          <p>{w(notice)}</p>
          {data.status === "scoring" ? <SortSince caseId={caseId} changed={changed} locale={locale} /> : <ToIssues caseId={caseId} status={data.status} />}
        </Notice>
      ) : (
        <>
          {startMessage && <Notice tone={startMessage.tone}>{startMessage.text}</Notice>}
          {pile !== "none" && (
            <div className="rd-piles__start">
              <Button disabled={starting} onClick={() => void start()}>
                {w("piles.start")}
              </Button>
              {canSpotCheck && (data.counts.none ?? 0) > 0 && (
                <LinkButton variant="secondary" to={checkLink(caseId, 0)}>
                  {w("piles.spot_heading")}
                </LinkButton>
              )}
            </div>
          )}
          <p>{w(coreTotal > 0 ? "piles.total_core" : "piles.total", totals)}</p>
          <nav aria-label={w("piles.groups")} className="rd-piles__groups">
            <Link className="rd-pile-tab" to={orderLink(caseId, "core")} aria-current={pile === "core" ? "page" : undefined}>
              <span>{w("piles.group_core")}</span>{" "}
              {core.data && <span className="rd-pile-tab__count">{w("piles.core_progress", { read: count(core.data.core_read, locale), total: count(coreTotal, locale) })}</span>}
            </Link>
            {visible.map((p) => (
              <Link key={p} className="rd-pile-tab" to={orderLink(caseId, p)} aria-current={p === pile ? "page" : undefined}>
                <span>{w(`piles.group_${p}` as WordKey)}</span> <span className="rd-pile-tab__count">{count(data.counts[p] ?? 0, locale)}</span>
              </Link>
            ))}
          </nav>
          {data.updating && <Notice tone="info">{w("piles.updating")}</Notice>}
          {data.status === "partial" && <Notice tone="amber">{w("piles.partial")}</Notice>}
          {pile === "none" && (
            <SpotCheck
              caseId={caseId}
              locale={locale}
              changed={changed}
              canAnswer={canSpotCheck}
              onApplied={reload}
            />
          )}
          {entries.length === 0 ? (
            <p className="rd-note">{w("piles.empty")}</p>
          ) : (
            <Parts caseId={caseId} entries={entries} terms={data.terms} locale={locale} />
          )}
          {moreProblem && <Notice tone="error">{moreProblem}</Notice>}
          {next !== null && (
            <>
              <p>{w(pile === "core" ? "piles.more_core" : "piles.more_waiting")}</p>
              <Button variant="secondary" onClick={showMore}>
                {w("piles.more")}
              </Button>
            </>
          )}
          {pile === "unreadable" && (
            <LinkButton variant="secondary" to={`/cases/${caseId}/read/couldnt-read`}>
              {w("piles.couldnt_read_flow")}
            </LinkButton>
          )}
        </>
      )}
    </div>
  );
}
