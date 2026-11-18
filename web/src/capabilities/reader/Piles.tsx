// Screen 9c, Reading by what matters (decision 0039, when focused review is on for the case): the entries in groups by how well they match
// the words the expert chose, a way into each entry's page (where "I've read this" is, after the page was opened), and
// the spot check of the "not matched" group. The server sorts and records everything (which group, what was read, the
// draw and its answers); nothing is hidden and page order is one tap away. The answers carry ids and page numbers,
// never the words of a page, and the address carries term ids, never the expert's own words (rule 6).
import { useEffect, useState } from "react";
import { Link, Navigate, useSearchParams } from "react-router-dom";
import { useCaseFrame } from "../../foundation/lib/caseFrame";
import { errorMessage } from "../../foundation/lib/errors";
import { humanise } from "../../foundation/i18n";
import { formatDay } from "../../foundation/i18n/dates";
import { useResource } from "../../foundation/lib/useResource";
import { useOnCaseChange } from "../../foundation/lib/sse";
import { useFocusChoice } from "../../foundation/lib/focus";
import { api, unwrap, type Schemas } from "../../foundation/platform-client";
import { Button, LinkButton, LoadError, Loading, Notice } from "../../foundation/ui";
import { count } from "./data";
import { w, type WordKey } from "./words";

type Entry = Schemas["PileEntry"];
type Spot = Schemas["FocusSpotCheckOut"];
type Pile = Schemas["PileList"];

const PILES = ["match", "possible", "always", "unreadable", "none", "unsorted"] as const;
type PileKey = (typeof PILES)[number];

const isPile = (v: string | null): v is PileKey => PILES.includes(v as PileKey);

/** The address of an entry's page: the entry (so the page reads it), the matched word ids and the ids of the terms that
 * found them. The page names the terms itself from the expert's list: no word of theirs goes in the address. */
export function pageLink(caseId: string, entry: { id: string; first_page: number; matched?: Entry["matched"] }): string {
  const query = new URLSearchParams({ entry: entry.id });
  const matched = entry.matched ?? [];
  const ids = matched.flatMap((m) => m.word_ids);
  if (ids.length) query.set("match", ids.join(","));
  const termIds = [...new Set(matched.map((m) => m.term_id))];
  if (termIds.length) query.set("term_id", termIds.join(","));
  return `/cases/${caseId}/read/${entry.first_page}?${query.toString()}`;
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
          <LinkButton variant="secondary" to={pageLink(caseId, entry)}>
            {w("piles.read_page", { page: entry.first_page })}
          </LinkButton>
          <span className="rd-pile-entry__read">{w(entry.read ? "piles.is_read" : "piles.not_read")}</span>
        </div>
      </article>
    </li>
  );
}

function SpotCheck({ caseId, locale, onChanged, canAnswer }: { caseId: string; locale: string | null | undefined; onChanged: number; canAnswer: boolean }) {
  const path = { params: { path: { case_id: caseId } } };
  const spot = useResource(() => unwrap(api.GET("/v1/cases/{case_id}/focus/spot-check", path)), [caseId, onChanged]);
  const [mine, setMine] = useState<Spot | null>(null);
  const [offer, setOffer] = useState(false);
  const [word, setWord] = useState("");
  const [message, setMessage] = useState<{ tone: "error" | "success"; text: string } | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [pending, setPending] = useState(false); // one answer at a time: a second tap while one is saving does nothing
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
    if (pending) return;
    setPending(true);
    setProblem(null);
    try {
      const out = await unwrap(
        api.PUT("/v1/cases/{case_id}/focus/spot-check/answers/{entry_id}", { params: { path: { case_id: caseId, entry_id: entry.id } }, body: { answer: value } }),
      );
      setMine(out);
      if (out.offer_add_word) setOffer(true);
    } catch (error) {
      setProblem(errorMessage(error, { not_read: "reader.piles.spot_read_first" }));
    } finally {
      setPending(false);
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
        canAnswer && (
          <Button variant="secondary" onClick={draw}>
            {w("piles.spot_show")}
          </Button>
        )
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
                  <LinkButton variant="secondary" to={pageLink(caseId, e)}>
                    {w("piles.read_page", { page: e.first_page })}
                  </LinkButton>
                  {e.answer ? (
                    <span className="rd-pile-entry__read">{w(e.answer === "relevant" ? "piles.spot_said_matters" : "piles.spot_said_not")}</span>
                  ) : !canAnswer ? null : !e.read ? (
                    <span className="rd-pile-entry__read">{w("piles.spot_read_first")}</span>
                  ) : (
                    <>
                      <Button disabled={pending} onClick={() => answer(e, "relevant")}>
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
  const choice = useFocusChoice(caseId); // the staff flag and the expert's choice for the case, resolved by the server
  const on = choice.data?.on === true;
  const list = useResource(
    () => unwrap(api.GET("/v1/cases/{case_id}/entries", { params: { path: { case_id: caseId }, query: { pile } } })),
    [caseId, pile],
  );
  const [more, setMore] = useState<{ entries: Entry[]; next: number | null } | null>(null);
  const [changed, setChanged] = useState(0);
  const [moreProblem, setMoreProblem] = useState<string | null>(null);
  useEffect(() => {
    setMore(null);
    setMoreProblem(null);
  }, [list.data]);
  useOnCaseChange(on ? caseId : null, () => {
    list.reload();
    setChanged((n) => n + 1);
  });

  if (!choice.data) return choice.error ? <Navigate to={`/cases/${caseId}/read`} replace /> : <Loading />;
  if (!on) return <Navigate to={`/cases/${caseId}/read`} replace />;
  const data = list.data;
  if (!data) return list.error ? <LoadError onRetry={list.reload} /> : <Loading />;

  const entries = [...data.entries, ...(more?.entries ?? [])];
  const next = more ? more.next : data.next_cursor;
  const locale = pack.locale;
  const canSpotCheck = item.allowed_actions.includes("focus.spot_check");
  const visible = PILES.filter((p) => p !== "unsorted" || (data.counts.unsorted ?? 0) > 0 || p === pile);

  async function showMore() {
    if (next === null) return;
    setMoreProblem(null);
    try {
      const page = await unwrap(api.GET("/v1/cases/{case_id}/entries", { params: { path: { case_id: caseId }, query: { pile, cursor: next } } }));
      setMore({ entries: [...(more?.entries ?? []), ...page.entries], next: page.next_cursor });
    } catch (error) {
      setMoreProblem(errorMessage(error));
    }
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
            {visible.map((p) => (
              <Link
                key={p}
                className="rd-pile-tab"
                to={`/cases/${caseId}/read/piles?pile=${p}`}
                aria-current={p === pile ? "page" : undefined}
              >
                <span>{w(`piles.group_${p}` as WordKey)}</span> <span className="rd-pile-tab__count">{count(data.counts[p] ?? 0, locale)}</span>
              </Link>
            ))}
          </nav>
          {data.status === "partial" && <Notice tone="amber">{w("piles.partial")}</Notice>}
          {entries.length === 0 ? (
            <p className="rd-note">{w("piles.empty")}</p>
          ) : (
            <ul className="rd-pile-list">
              {entries.map((e) => (
                <EntryRow key={e.id} caseId={caseId} entry={e} terms={data.terms} locale={locale} />
              ))}
            </ul>
          )}
          {moreProblem && <Notice tone="error">{moreProblem}</Notice>}
          {next !== null && (
            <Button variant="secondary" onClick={showMore}>
              {w("piles.more")}
            </Button>
          )}
          {pile === "unreadable" && (
            <LinkButton variant="secondary" to={`/cases/${caseId}/read/couldnt-read`}>
              {w("piles.couldnt_read_flow")}
            </LinkButton>
          )}
          {pile === "none" && <SpotCheck caseId={caseId} locale={locale} onChanged={changed} canAnswer={canSpotCheck} />}
        </>
      )}
    </div>
  );
}
