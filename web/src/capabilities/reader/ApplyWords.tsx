// Screen 9c, the last step of the spot check: using the words the expert found. The server confirms the issues as they
// stand with them, so whatever waits to be confirmed is shown before the button, and what was shown goes back with the
// step (`seen`): the server refuses anything the expert was not shown (audit row R10-13).
import { formatDay } from "../../foundation/i18n/dates";
import { screenPath } from "../../foundation/lib/screens";
import { useResource } from "../../foundation/lib/useResource";
import { api, unwrap, type Schemas } from "../../foundation/platform-client";
import { Button, LinkButton, LoadError, Loading, Notice } from "../../foundation/ui";
import { w } from "./words";

type Focus = Schemas["FocusOut"];
type Locale = string | null | undefined;

/** A word two topics share has a row for each; to the expert it is one word. */
const once = (words: string[]) => words.filter((word, i) => words.findIndex((other) => other.toLowerCase() === word.toLowerCase()) === i);

const waits = (focus: Focus) => focus.pending_changes || focus.packs_updated || focus.unticked_for_you > 0;

function Waiting({ caseId, focus, locale }: { caseId: string; focus: Focus; locale: Locale }) {
  const issues = screenPath("issues", { caseId });
  const used = (terms: string[]) => (terms.length > 0 ? w("piles.confirms_words", { words: terms.join(", ") }) : w("piles.confirms_no_words"));
  return (
    <Notice tone="amber">
      <p>{w("piles.confirms_lead")}</p>
      <ul className="rd-spot__confirms" aria-label={w("piles.confirms_list")}>
        {focus.issues.map((i) => (
          <li key={i.id}>
            <span>{w("piles.confirms_issue", { number: i.number, text: i.confirmed_text ?? i.text_verbatim })}</span>
            <span className="rd-spot__confirms-words">{i.status === "removed" ? w("piles.confirms_removed") : used(once(i.terms.filter((x) => x.ticked).map((x) => x.term)))}</span>
          </li>
        ))}
        <li>{focus.index_date ? w("piles.confirms_event", { date: formatDay(focus.index_date, locale) }) : w("piles.confirms_no_event")}</li>
        {focus.period && <li>{w("piles.confirms_period", { from: formatDay(focus.period.start, locale), to: formatDay(focus.period.end, locale) })}</li>}
        {focus.unticked_for_you > 0 && <li>{w("piles.confirms_unticked", { count: focus.unticked_for_you })}</li>}
      </ul>
      {issues && (
        <LinkButton variant="outline" to={issues}>
          {w("piles.unticked_link")}
        </LinkButton>
      )}
    </Notice>
  );
}

/** The button that uses the words, under what else it confirms. Nothing can be pressed before that is known. */
export function ApplyWords({ caseId, locale, changed, pending, onUse }: { caseId: string; locale: Locale; changed: string; pending: boolean; onUse: (seen: string) => void }) {
  const issues = useResource(() => unwrap(api.GET("/v1/cases/{case_id}/focus", { params: { path: { case_id: caseId } } })), [caseId, changed]);
  const focus = issues.data;
  if (!focus) return issues.error ? <LoadError onRetry={issues.reload} /> : <Loading inline />;
  return (
    <>
      {waits(focus) && <Waiting caseId={caseId} focus={focus} locale={locale} />}
      <Button disabled={pending || issues.loading} onClick={() => onUse(focus.fingerprint)}>
        {w("piles.use_words")}
      </Button>
    </>
  );
}
