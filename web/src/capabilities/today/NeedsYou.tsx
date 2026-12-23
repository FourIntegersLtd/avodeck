// The "N things need you" list (S03): one card per case, its next step first (U-078). Slices say what
// needs doing with NeedsYouItem rows; a late report or a half-made case needs no row to show.
import { hasMessage, t } from "../../foundation/i18n";
import { formatDay } from "../../foundation/i18n/dates";
import { needsYouIcon } from "../../foundation/lib/needsYouIcons";
import { carryOnPath, screenPath } from "../../foundation/lib/screens";
import { useSession } from "../../foundation/lib/session";
import type { Schemas } from "../../foundation/platform-client";
import { IconTile, LinkButton } from "../../foundation/ui";
import { caseHref, Icon, startedLine, type CaseCard } from "./shared";

type Item = Schemas["NeedsYouItem"];
interface Entry {
  key: string;
  card: CaseCard | undefined;
  late: boolean;
  needs: Item[];
}

const isLate = (card: CaseCard | undefined) => Boolean(card?.late);

// A row that opens something outside its case (your profile) is about you, not that case.
const aboutCase = (item: Item) => {
  const path = screenPath(item.screen, { caseId: item.case_id, params: item.params as Record<string, unknown> });
  return !path || path.startsWith(`/cases/${item.case_id}`);
};

/** One entry per case (a row about no case stands alone), late reports first, then the server's ranking. */
export function needsByCase(items: Item[], cases: CaseCard[]): Entry[] {
  const entries = new Map<string, Entry>();
  const entry = (key: string, caseId: string | null) => {
    const found = entries.get(key);
    if (found) return found;
    const card = cases.find((c) => c.case_id === caseId);
    const made = { key, card, late: isLate(card), needs: [] as Item[] };
    entries.set(key, made);
    return made;
  };
  for (const item of [...items].sort((a, b) => a.rank - b.rank)) {
    const caseId = aboutCase(item) ? item.case_id : null;
    entry(caseId ?? `${item.kind}-${item.rank}`, caseId).needs.push(item);
  }
  for (const card of cases) if (isLate(card) || card.status === "draft") entry(card.case_id, card.case_id);
  // Map and sort both keep the order things arrived in, so only lateness moves a case.
  return [...entries.values()].sort((a, b) => Number(b.late) - Number(a.late));
}

export function NeedsYou({ items, cases }: { items: Item[]; cases: CaseCard[] }) {
  const entries = needsByCase(items, cases);
  return (
    <section aria-labelledby="needs-you" className="av-section av-card av-needs-card">
      <h2 id="needs-you">{entries.length ? t("today.needs_you.heading", { count: entries.length }) : t("today.needs_you.none")}</h2>
      {entries.length > 0 && (
        <ol className="av-needs">
          {entries.map((e, index) => (
            <Card key={e.key} entry={e} cases={cases} first={index === 0} />
          ))}
        </ol>
      )}
    </section>
  );
}

function Card({ entry: { card, late, needs }, cases, first }: { entry: Entry; cases: CaseCard[]; first: boolean }) {
  const { me } = useSession();
  const [next, ...others] = needs;
  const main = next ? describe(next, card) : null;
  const icon = next ? needsYouIcon(next.kind, Boolean(next.due_at)) : ({ glyph: "clock", tone: "amber" } as const);
  const carryOn = card?.carry_on;
  const started = startedLine(card, cases, me.person.locale);
  const target = main ? main.target : card ? { to: carryOnPath(carryOn, card.case_id) ?? caseHref(card.case_id), text: t("today.carry_on") } : null;
  return (
    <li className="av-needs__item av-hairline-row">
      <IconTile tone={icon.tone}>
        <Icon glyph={icon.glyph} size={26} />
      </IconTile>
      <div className="av-needs__text">
        <p className="av-needs__title">{main ? main.title : card?.label}</p>
        {started && <p className="av-muted">{started}</p>}
        {late && card?.due_date && <p>{t("today.late", { date: formatDay(card.due_date, me.person.locale) })}</p>}
        {main?.detail && <p className="av-muted">{main.detail}</p>}
        {others.map((item) => {
          const other = describe(item, card);
          return (
            <div key={`${item.kind}-${item.rank}`} className="av-row">
              <span>{other.words}</span>
              {other.target && (
                <LinkButton to={other.target.to} variant="quiet">
                  {other.target.text}
                </LinkButton>
              )}
            </div>
          );
        })}
      </div>
      {target && (
        <LinkButton to={target.to} variant={first ? "primary" : "secondary"}>
          {target.text}
        </LinkButton>
      )}
    </li>
  );
}

/** A row's words, its heading (which names the case) and where its button goes. */
function describe(item: Item, card: CaseCard | undefined) {
  const caseLabel = card?.label ?? "";
  const params = { ...(item.params as Record<string, string | number>), case: caseLabel, count: item.count ?? undefined, minutes: item.minutes ?? undefined };
  const known = hasMessage(item.label_key);
  const detailKey = item.label_key.replace(/\.label$/, ".detail");
  const path = screenPath(item.screen, { caseId: item.case_id, params: item.params as Record<string, unknown> });
  const target = path && hasMessage(item.action_key) ? { to: path, text: t(item.action_key, params) } : item.case_id ? { to: `/cases/${item.case_id}`, text: t("today.needs_you.open") } : null;
  const words = known ? t(item.label_key, params) : t("today.needs_you.fallback", { case: caseLabel });
  // The board names the case first ("Mrs A · 127 pages still to read") unless the words already
  // do, or the row opens something outside the case (your profile).
  const namesCase = !known || t(item.label_key, { ...params, case: "\u0001" }).includes("\u0001");
  const shape = t("today.needs_you.title", { case: "\u0001", words: "\u0002" });
  const before = shape.slice(shape.indexOf("\u0001") + 1, shape.indexOf("\u0002"));
  const after = shape.slice(shape.indexOf("\u0002") + 1);
  const title =
    caseLabel && !namesCase ? (
      <>
        <span>{caseLabel}</span>
        {before}
        <span>{words}</span>
        {after}
      </>
    ) : (
      words
    );
  const detail = known && detailKey !== item.label_key && hasMessage(detailKey) ? t(detailKey, params) : null;
  return { words, title, detail, target };
}
