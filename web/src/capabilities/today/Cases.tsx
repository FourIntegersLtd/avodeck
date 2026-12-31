// S03c Cases (every case in one searchable list) and S03e Cases (empty).
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { formatDue, t } from "../../foundation/i18n";
import { partyLine } from "../../foundation/lib/pack";
import { carryOnPath, hasScreen, screenPath } from "../../foundation/lib/screens";
import { useSession } from "../../foundation/lib/session";
import { useResource } from "../../foundation/lib/useResource";
import { api, unwrap, type Schemas } from "../../foundation/platform-client";
import { LinkButton, LoadError, Loading, SectionIcon, SegmentedControl, stepLabel } from "../../foundation/ui";
import { HowCaseWorks } from "./HowCaseWorks";
import { BalanceFooter, Icon, StepRing, caseHref, combination, startedLine, usePacks, type CaseCard, type CasePack } from "./shared";

export function Cases() {
  const { me } = useSession();
  // The server searches and filters; the address holds what was asked, so a reload or a link keeps it.
  const [params, setParams] = useSearchParams();
  const org = params.get("organisation_id");
  const q = params.get("q") ?? "";
  const [query, setQuery] = useState(q);
  useEffect(() => {
    if (query.trim() === q) return;
    const wait = setTimeout(() => setParams((p) => withParam(p, "q", query.trim()), { replace: true }), 250); // clock, not data: waits for typing to pause
    return () => clearTimeout(wait);
  }, [query, q, setParams]);
  const setOrg = (next: string | null) => setParams((p) => withParam(p, "organisation_id", next ?? ""), { replace: true });
  const today = useResource(
    () => unwrap(api.GET("/v1/today", { params: { query: { ...(org ? { organisation_id: org } : {}), ...(q ? { q } : {}) } } })),
    [org, q],
    { cache: "today/Cases#Cases:today" },
  );
  // A search narrows the rows only: the counts and the footer come from the unsearched list (U-061).
  const whole = useResource(
    () => (q ? unwrap(api.GET("/v1/today", { params: { query: org ? { organisation_id: org } : {} } })) : Promise.resolve(null)),
    [org, q],
  );
  const data = today.data;
  const unsearched = q ? whole.data : data;
  const packs = usePacks(data?.cases);
  const allPacks = usePacks(unsearched?.cases);
  // Empty means the person has no open case at all (the chips' counts ignore the search), not "nothing matched".
  const empty = Boolean(data) && data!.organisations.every((o) => o.open_count === 0) && data!.cases.length === 0;
  return (
    <div className="av-page">
      <div className="av-today__head">
        <div>
          <h1 className="av-today__title">{t("cases.title")}</h1>
          <p className="av-muted">{t(empty ? "cases.empty.intro" : "cases.intro")}</p>
        </div>
        {hasScreen("new_case") && !empty && (
          <div className="av-today__actions">
            <HowCaseWorks steps={stepKeys(packs.data)} />
            <LinkButton to={screenPath("new_case")!}>
              <Icon d="M12 5v14M5 12h14" />
              {t("today.cases.new")}
            </LinkButton>
          </div>
        )}
      </div>
      {today.error && <LoadError onRetry={today.reload} />}
      {!data && !today.error && <Loading />}
      {data && empty && <CasesEmpty />}
      {data && !empty && (
        <>
          <List data={data} counts={unsearched ?? data} packs={packs.data} locale={me.person.locale} org={org} setOrg={setOrg} query={query} setQuery={setQuery} />
          <BalanceFooter packs={allPacks.data} />
        </>
      )}
    </div>
  );
}

/** The steps in the first loaded case's pack; with none (no cases yet) the walkthrough uses its own order. */
function stepKeys(packs: Map<string, CasePack> | undefined): string[] | undefined {
  const first = packs?.values().next().value;
  const keys = ((first?.workflow_steps ?? []) as Array<{ key: string }>).map((s) => s.key);
  return keys.length > 0 ? keys : undefined;
}

function withParam(p: URLSearchParams, key: string, value: string) {
  const next = new URLSearchParams(p);
  if (value) next.set(key, value);
  else next.delete(key);
  return next;
}

interface ListProps {
  data: Schemas["Today"];
  counts: Schemas["Today"];
  packs: Map<string, CasePack> | undefined;
  locale: string | null | undefined;
  org: string | null;
  setOrg: (org: string | null) => void;
  query: string;
  setQuery: (q: string) => void;
}

function List({ data, counts, packs, locale, org, setOrg, query, setQuery }: ListProps) {
  const shown = data.cases;
  const orgName = (o: Schemas["TodayOrganisation"]) => (o.kind === "personal" ? t("today.filter.personal") : o.name);
  return (
    <section aria-labelledby="your-cases" className="av-section">
      <h2 id="your-cases" className="av-visually-hidden">
        {t("today.cases.title")}
      </h2>
      <div className="av-cases-tools">
        <input type="search" className="av-input av-cases-search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder={t("cases.search")} aria-label={t("cases.search")} />
        {data.organisations.length > 1 && (
          <SegmentedControl
            label={t("today.filter.label")}
            value={org ?? "all"}
            onChange={(v) => setOrg(v === "all" ? null : v)}
            options={[
              { value: "all", label: t("today.filter.option", { name: t("today.filter.all"), count: data.organisations.reduce((n, o) => n + o.open_count, 0) }) },
              ...data.organisations.map((o) => ({ value: o.id, label: t("today.filter.option", { name: orgName(o), count: o.open_count }) })),
            ]}
          />
        )}
        <p className="av-muted">{t("today.cases.counts", { open: counts.open_count, closed: counts.closed_count })}</p>
      </div>
      {shown.length === 0 ? (
        <p>{t("cases.none_match")}</p>
      ) : (
        <div className="av-card av-cases-table">
          <div className="av-cases-row av-cases-row--head" aria-hidden="true">
            <span>{t("cases.col.case")}</span>
            <span>{t("cases.col.side")}</span>
            <span>{t("cases.col.step")}</span>
            <span>{t("cases.col.due")}</span>
          </div>
          <ul className="av-cases-list">
            {shown.map((c) => (
              <li key={c.case_id}>
                <Row card={c} pack={packs?.get(combination(c))} locale={locale} started={startedLine(c, shown, locale)} />
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

function Row({ card, pack, locale, started }: { card: CaseCard; pack: CasePack | undefined; locale: string | null | undefined; started: string | null }) {
  const steps = (pack?.workflow_steps ?? []) as Array<{ key: string }>;
  const index = steps.findIndex((s) => s.key === card.stage);
  // A half-made case says so and opens where it was left.
  const draft = card.status === "draft";
  const carryOn = card.carry_on;
  return (
    <Link to={(draft && carryOnPath(carryOn, card.case_id)) || caseHref(card.case_id)} className="av-cases-row">
      <span className="av-cases-row__name">
        <strong>{card.label}</strong>
        {started && <span className="av-muted">{started}</span>}
        {card.organisation_kind !== "personal" && <span className="av-badge av-badge--org">{card.organisation_name}</span>}
        {card.on_hold && <span className="av-badge av-badge--look">{t("case.on_hold")}</span>}
        {draft && <span className="av-badge av-badge--look">{t("cases.not_finished")}</span>}
        {draft && <span className="av-cases-row__carry">{t("today.carry_on")}</span>}
      </span>
      <span>{partyLine(pack, card.party_role)}</span>
      <span className="av-cases-row__step">
        {index >= 0 && card.stage && (
          <>
            <StepRing step={stepLabel(card.stage)} number={index + 1} total={steps.length} />
            <span>
              <span className="av-cases-row__word">{stepLabel(card.stage)}</span>
              <span className="av-muted">{t("cases.step_of", { number: index + 1, total: steps.length })}</span>
            </span>
          </>
        )}
      </span>
      {/* The year sits under the day, so two dues a year apart never read the same. */}
      <span className="av-cases-row__due">
        {card.due_date && (
          <>
            {/* A screen reader hears the date as one; on screen the year is its own line. */}
            <span className="av-visually-hidden">{`${formatDue(card.due_date, locale ?? pack?.locale)} ${card.due_date.slice(0, 4)}`}</span>
            <span aria-hidden="true">{formatDue(card.due_date, locale ?? pack?.locale)}</span>
            <span className="av-muted" aria-hidden="true">{card.due_date.slice(0, 4)}</span>
          </>
        )}
      </span>
    </Link>
  );
}

const CARDS = [
  { key: "papers", glyph: "page" },
  { key: "safe", glyph: "shield" },
  { key: "team", glyph: "people" },
] as const;

/** S03e: one clear way to start, and three short reassurances. */
function CasesEmpty() {
  return (
    <>
      <section className="av-card av-cases-empty">
        <div className="av-cases-empty__message">
          <SectionIcon glyph="folder" />
          <h2>{t("cases.empty.title")}</h2>
          <p className="av-muted">{t("cases.empty.body")}</p>
          <div className="av-today__actions av-today__actions--centre">
            {hasScreen("new_case") && (
              <LinkButton to={screenPath("new_case")!}>
                <Icon d="M12 5v14M5 12h14" />
                {t("cases.empty.start")}
              </LinkButton>
            )}
            <HowCaseWorks />
          </div>
        </div>
      </section>
      <div className="av-cases-empty__cards">
        {CARDS.map((c) => (
          <section key={c.key} className="av-card av-stack">
            <SectionIcon glyph={c.glyph} />
            <h3>{t(`cases.empty.${c.key}.title`)}</h3>
            <p className="av-muted">{t(`cases.empty.${c.key}.body`)}</p>
          </section>
        ))}
      </div>
    </>
  );
}
