// Screen 9c, Reading by what matters (decision 0039, flag `focus_filter`): the entries in groups by how well they match
// the words the expert chose, one "I've read this" for each entry, and the spot check of the "not matched" group.
// The server sorts and records everything (which group, what was read, the draw and its answers); nothing is hidden
// and page order is one tap away. The answers carry ids and page numbers, never the words of a page.
import { useEffect, useRef, useState } from "react";
import { Link, Navigate, useSearchParams } from "react-router-dom";
import { useCaseFrame } from "../../foundation/lib/caseFrame";
import { errorMessage } from "../../foundation/lib/errors";
import { humanise } from "../../foundation/i18n";
import { formatDay } from "../../foundation/i18n/dates";
import { useResource } from "../../foundation/lib/useResource";
import { useOnCaseChange } from "../../foundation/lib/sse";
import { api, unwrap, type Schemas } from "../../foundation/platform-client";
import { Button, LinkButton, LoadError, Loading, Notice } from "../../foundation/ui";
import { count } from "./data";
import { w, type WordKey } from "./words";

type Entry = Schemas["PileEntry"];
type Spot = Schemas["FocusSpotCheckOut"];
type Pile = Schemas["PileList"];

export const FLAG = "focus_filter";
const PILES = ["match", "possible", "always", "unreadable", "none"] as const;
type PileKey = (typeof PILES)[number];

const isPile = (v: string | null): v is PileKey => PILES.includes(v as PileKey);

/** The address of an entry's page with the words that matched and the term that found them (the page marks them). */
export function pageLink(caseId: string, entry: Entry, terms: Pile["terms"]): string {
  const query = new URLSearchParams();
  const ids = entry.matched.flatMap((m) => m.word_ids);
  if (ids.length) query.set("match", ids.join(","));
  const names = [...new Set(entry.matched.map((m) => terms.find((t) => t.id === m.term_id)?.term).filter(Boolean))];
  if (names.length) query.set("term", names.join(", "));
  const qs = query.toString();
  return `/cases/${caseId}/read/${entry.first_page}${qs ? `?${qs}` : ""}`;
}

function EntryRow({
  caseId,
  entry,
  terms,
  locale,
  isRead,
  onRead,
}: {
  caseId: string;
  entry: Entry;
  terms: Pile["terms"];
  locale: string | null | undefined;
  isRead: boolean;
  onRead: (entry: Entry, dwellSeconds: number) => Promise<void>;
}) {
  const shownAt = useRef(Date.now());
  const names = [...new Set(entry.matched.map((m) => terms.find((t) => t.id === m.term_id)?.term).filter((n): n is string => !!n))];
  return (
    <li>
      <article className="rd-pile-entry" aria-label={w("piles.entry_label", { page: entry.first_page })}>
        <div className="rd-pile-entry__head">
          <span className="rd-pile-entry__kind">{humanise(entry.kind)}</span>
          {entry.event_date && <span className="rd-pile-entry__date">{formatDay(entry.event_date, locale)}</span>}
        </div>
        {names.length > 0 && (
          <ul className="rd-chips">
            {names.map((n) => (
              <li key={n} className="rd-chip">
                {n}
              </li>
            ))}
          </ul>
        )}
        <div className="rd-pile-entry__actions">
          <LinkButton variant="secondary" to={pageLink(caseId, entry, terms)}>
            {w("piles.read_page", { page: entry.first_page })}
          </LinkButton>
          {isRead ? (
            <span className="rd-pile-entry__read">{w("piles.is_read")}</span>
          ) : (
            <Button onClick={() => onRead(entry, Math.round((Date.now() - shownAt.current) / 1000))}>{w("piles.read")}</Button>
          )}
        </div>
      </article>
    </li>
  );
}

function SpotCheck({ caseId, locale, onChanged }: { caseId: string; locale: string | null | undefined; onChanged: number }) {
  const path = { params: { path: { case_id: caseId } } };
  const spot = useResource(() => unwrap(api.GET("/v1/cases/{case_id}/focus/spot-check", path)), [caseId, onChanged]);
  const [mine, setMine] = useState<Spot | null>(null);
  const [offer, setOffer] = useState(false);
  const [word, setWord] = useState("");
  const [message, setMessage] = useState<{ tone: "error" | "success"; text: string } | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  useEffect(() => setMine(null), [onChanged]);
  const view = mine ?? spot.data;
  if (!view) return spot.error ? <LoadError onRetry={spot.reload} /> : <Loading inline />;

  async function draw() {
    setProblem(null);
    try {
      setMine(await unwrap(api.POST("/v1/cases/{case_id}/focus/spot-check", path)));
    } catch (error) {
      setProblem(errorMessage(error));
    }
  }
  async function answer(entry: Schemas["SpotEntry"], value: "relevant" | "not_relevant") {
    setProblem(null);
    try {
      const out = await unwrap(
        api.PUT("/v1/cases/{case_id}/focus/spot-check/answers/{entry_id}", { params: { path: { case_id: caseId, entry_id: entry.id } }, body: { answer: value } }),
      );
      setMine(out);
      if (out.offer_add_word) setOffer(true);
    } catch (error) {
      setProblem(errorMessage(error));
    }
  }
  async function add() {
    const term = word.trim();
    if (!term) return;
    setMessage(null);
    try {
      await unwrap(api.POST("/v1/cases/{case_id}/focus/spot-check/add-word", { params: { path: { case_id: caseId } }, body: { term } }));
      setMessage({ tone: "success", text: w("piles.add_done") });
      setWord("");
      setOffer(false);
    } catch (error) {
      setMessage({ tone: "error", text: errorMessage(error, { not_available: "reader.piles.add_unavailable" }) });
    }
  }

  return (
    <section className="rd-spot" aria-labelledby="rd-spot-heading">
      <h2 id="rd-spot-heading">{w("piles.spot_heading")}</h2>
      <p>{w("piles.spot_lead")}</p>
      {problem && <Notice tone="error">{problem}</Notice>}
      {!view.drawn ? (
        <Button variant="secondary" onClick={draw}>
          {w("piles.spot_show")}
        </Button>
      ) : (
        <ul className="rd-pile-list">
          {view.entries.map((e) => (
            <li key={e.id}>
              <article className="rd-pile-entry" aria-label={w("piles.entry_label", { page: e.first_page })}>
                <div className="rd-pile-entry__head">
                  <span className="rd-pile-entry__kind">{humanise(e.kind)}</span>
                  {e.event_date && <span className="rd-pile-entry__date">{formatDay(e.event_date, locale)}</span>}
                </div>
                <div className="rd-pile-entry__actions">
                  <LinkButton variant="secondary" to={`/cases/${caseId}/read/${e.first_page}`}>
                    {w("piles.read_page", { page: e.first_page })}
                  </LinkButton>
                  {e.answer ? (
                    <span className="rd-pile-entry__read">{w(e.answer === "relevant" ? "piles.spot_said_matters" : "piles.spot_said_not")}</span>
                  ) : (
                    <>
                      <Button onClick={() => answer(e, "relevant")}>{w("piles.spot_matters")}</Button>
                      <Button variant="secondary" onClick={() => answer(e, "not_relevant")}>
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
      {view.answered && <Notice tone="success">{w("piles.spot_done")}</Notice>}
      {offer && (
        <form
          className="rd-spot__add"
          onSubmit={(e) => {
            e.preventDefault();
            void add();
          }}
        >
          <p>{w("piles.add_lead")}</p>
          <label className="rd-spot__label">
            {w("piles.add_label")}
            <input className="rd-spot__input" value={word} maxLength={100} onChange={(e) => setWord(e.target.value)} />
          </label>
          <Button type="submit" disabled={!word.trim()}>
            {w("piles.add_button")}
          </Button>
        </form>
      )}
      {message && <Notice tone={message.tone}>{message.text}</Notice>}
    </section>
  );
}

export function Piles() {
  const { item, pack } = useCaseFrame();
  const caseId = item.id;
  const [params] = useSearchParams();
  const asked = params.get("pile");
  const pile: PileKey = isPile(asked) ? asked : "match";
  const flags = useResource(() => unwrap(api.GET("/v1/feature-flags")), []);
  const on = flags.data?.flags?.[FLAG] === true;
  const list = useResource(
    () => unwrap(api.GET("/v1/cases/{case_id}/entries", { params: { path: { case_id: caseId }, query: { pile } } })),
    [caseId, pile],
  );
  const [more, setMore] = useState<{ entries: Entry[]; next: number | null } | null>(null);
  const [seen, setSeen] = useState<Set<string>>(new Set());
  const [problem, setProblem] = useState<string | null>(null);
  const [changed, setChanged] = useState(0);
  useEffect(() => setMore(null), [list.data]);
  useOnCaseChange(on ? caseId : null, () => {
    list.reload();
    setChanged((n) => n + 1);
  });

  if (!flags.data) return flags.error ? <Navigate to={`/cases/${caseId}/read`} replace /> : <Loading />;
  if (!on) return <Navigate to={`/cases/${caseId}/read`} replace />;
  const data = list.data;
  if (!data) return list.error ? <LoadError onRetry={list.reload} /> : <Loading />;

  const entries = [...data.entries, ...(more?.entries ?? [])];
  const next = more ? more.next : data.next_cursor;
  const locale = pack.locale;

  async function markRead(entry: Entry, dwell: number) {
    setProblem(null);
    try {
      await unwrap(api.POST("/v1/cases/{case_id}/entries/{entry_id}/read", { params: { path: { case_id: caseId, entry_id: entry.id } }, body: { dwell_seconds: dwell } }));
      setSeen((s) => new Set(s).add(entry.id));
    } catch (error) {
      setProblem(errorMessage(error));
    }
  }
  async function showMore() {
    if (next === null) return;
    const page = await unwrap(api.GET("/v1/cases/{case_id}/entries", { params: { path: { case_id: caseId }, query: { pile, cursor: next } } }));
    setMore({ entries: [...(more?.entries ?? []), ...page.entries], next: page.next_cursor });
  }
  const notice: WordKey | null =
    data.status === "scoring" ? "piles.scoring" : data.status === "failed" ? "piles.failed" : data.status === "none" ? "piles.not_chosen" : data.status === "idle" ? "piles.not_started" : null;

  return (
    <div className="rd-piles">
      <div className="rd-piles__bar">
        <h1>{w("piles.heading")}</h1>
        <LinkButton variant="secondary" to={`/cases/${caseId}/read`}>
          {w("piles.page_order")}
        </LinkButton>
      </div>
      <p className="rd-piles__lead">{w("piles.lead")}</p>
      {notice ? (
        <Notice tone={data.status === "failed" ? "amber" : "info"}>{w(notice)}</Notice>
      ) : (
        <>
          <nav aria-label={w("piles.groups")} className="rd-piles__groups">
            {PILES.map((p) => (
              <Link
                key={p}
                className="rd-pile-tab"
                to={p === "unreadable" ? `/cases/${caseId}/read/couldnt-read` : `/cases/${caseId}/read/piles?pile=${p}`}
                aria-current={p === pile ? "page" : undefined}
              >
                <span>{w(`piles.group_${p}` as WordKey)}</span> <span className="rd-pile-tab__count">{count(data.counts[p] ?? 0, locale)}</span>
              </Link>
            ))}
          </nav>
          {problem && <Notice tone="error">{problem}</Notice>}
          {entries.length === 0 ? (
            <p className="rd-note">{w("piles.empty")}</p>
          ) : (
            <ul className="rd-pile-list">
              {entries.map((e) => (
                <EntryRow key={e.id} caseId={caseId} entry={e} terms={data.terms} locale={locale} isRead={e.read || seen.has(e.id)} onRead={markRead} />
              ))}
            </ul>
          )}
          {next !== null && (
            <Button variant="secondary" onClick={showMore}>
              {w("piles.more")}
            </Button>
          )}
          {pile === "none" && <SpotCheck caseId={caseId} locale={locale} onChanged={changed} />}
        </>
      )}
    </div>
  );
}
