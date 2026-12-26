// S15 Your opinion (docs/design/screens/S15-Opinion.dc.html): the expert's own words on one question.
// Clicking a fact puts a marker in the text and keeps the server's own {fact_id, page_id, quote_verbatim}
// for it; the browser never builds a quote (rule 2). Nothing here writes or rewrites the opinion (rule 1).
// It saves by itself (If-Match on the version), asks which version to keep when another window saved first,
// shows the checks (warnings only) and lists earlier versions.
import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { errorMessage } from "../../foundation/lib/errors";
import { screenPath } from "../../foundation/lib/screens";
import { useResource } from "../../foundation/lib/useResource";
import { cacheGeneration } from "../../foundation/lib/resourceCache";
import { formatDay, formatMoment } from "../../foundation/i18n/dates";
import {
  api,
  ApiError,
  ifMatch,
  unwrap,
  type Schemas,
} from "../../foundation/platform-client";
import {
  Button,
  Checkbox,
  ChoicePills,
  ClipPlacingProvider,
  ClipsPanel,
  StaleChoice,
  DictationBar,
  LinkButton,
  LoadError,
  Loading,
  Notice,
  PageRef,
  hasClipMarker,
  ProseWithFigures,
  SectionIcon,
  type ClipRef,
  type ProseWithFiguresHandle,
} from "../../foundation/ui";
import { QuestionTabs, ReasonDialog, versionTag, WithQuestion, KindBadge, type Chosen } from "./shared";
import { CheckAndCite, type Checked, type Finding } from "./CheckAndCite";
import { useWriteClips } from "./useWriteClips";
import { Disclosure, ShortList } from "./Lists";
import { w } from "./words";
import { cites, MARKER, readable, toShown, toStored, type Label } from "./citeText";

type Workspace = Schemas["Workspace"];
type OpinionOut = Schemas["OpinionOut"];
type Citation = Schemas["Citation"];
const refTo = (c: Pick<Schemas["Chip"], "fact_id" | "page_id" | "quote_verbatim" | "fact_version">): Citation => ({
  fact_id: c.fact_id,
  page_id: c.page_id,
  quote_verbatim: c.quote_verbatim,
  fact_version: c.fact_version,
});

/** The server's page numbers for cited pages (N-015): a fact no longer listed still shows its page. */
function learnPages(pages: Map<string, number>, from: Pick<OpinionOut, "cited_pages"> | null | undefined) {
  for (const [page, n] of Object.entries(from?.cited_pages ?? {})) pages.set(page, n);
}

const focusOnOpen = (title: HTMLElement | null) => title?.focus(); // one function, so it runs once, on mount

type Fields = {
  body: string;
  refs: Citation[];
  /** The clips placed in the text, in the order of their `[[clip:n]]` markers. */
  clips: ClipRef[];
  view: string | null;
  provisional: boolean;
  test: string;
};
type Status = "saved" | "unsaved" | "saving" | "failed" | "stopped";
/** The page number in words the expert typed by hand ("page 1", "p. 12"): not a citation (U-062). */
const typedPage = (words: string) =>
  new RegExp(`\\b(?:${w("opinion.typed_page_words").split(",").join("|")})\\.?\\s*(\\d+)`, "i").exec(words)?.[1];
/** Focus the flagged sentence in the marked copy and bring it into view. */
function goToSentence(issue: Schemas["LintIssueOut"]) {
  const mark = document.getElementById(`flagged-${issue.sentence_start}`);
  mark?.focus();
  mark?.scrollIntoView?.({ block: "center" });
}
const CLIP_LINE = /^[ \t]*\[\[clip:\d+\]\][ \t]*$/gm;
/** The words only: a clip's marker line is a picture, not something to read. */
const hideClips = (text: string) => text.replace(CLIP_LINE, "");
const VERIFY_AT_CITE = "verify_at_cite";

/** Drop the citations whose marker is gone from the text and renumber the rest in their order. */
export function prune(body: string, refs: Citation[]): { body: string; refs: Citation[] } {
  const { kept, renumber } = renumbering(body, refs);
  if (kept.length === refs.length) return { body, refs };
  return { body: renumbered(body, renumber), refs: kept };
}

/** Where an offset in `body` lands once `prune` has renumbered the markers before it. */
export function pruneOffset(body: string, refs: Citation[], offset: number): number {
  return renumbered(body.slice(0, offset), renumbering(body, refs).renumber).length;
}

function renumbering(body: string, refs: Citation[]) {
  const used = new Set([...body.matchAll(MARKER)].map((m) => Number(m[1])));
  const kept: Citation[] = [];
  const renumber = new Map<number, number>();
  refs.forEach((ref, i) => {
    if (used.has(i + 1)) {
      kept.push(ref);
      renumber.set(i + 1, kept.length);
    }
  });
  return { kept, renumber };
}

function renumbered(text: string, renumber: Map<number, number>): string {
  return text.replace(MARKER, (whole, n: string) => {
    const next = renumber.get(Number(n));
    return next === undefined ? whole : `[[cite:${next}]]`;
  });
}

const CLIP_PROBLEMS = {
  not_alone: "opinion.clip_problem.not_alone",
  unknown_marker: "opinion.clip_problem.unknown_marker",
  numbering: "opinion.clip_problem.numbering",
  unused_ref: "opinion.clip_problem.unused_ref",
} as const;

/** The plain words for a clip the server refused: which one (by its place in the list), and what to do. When the
 * server lists the problems, each one is said on its own; otherwise the general words. */
function clipRefusal(err: ApiError): string {
  const listed = Array.isArray(err.extra.problems) ? (err.extra.problems as { code?: unknown; marker?: unknown }[]) : [];
  const said = listed
    .filter((p): p is { code: keyof typeof CLIP_PROBLEMS; marker?: unknown } => typeof p.code === "string" && p.code in CLIP_PROBLEMS)
    .map((p) => w(CLIP_PROBLEMS[p.code], { number: Number(p.marker ?? 0) }));
  if (said.length > 0) return [...new Set(said)].join(" ");
  return w("opinion.clip_refused", { number: Number(err.extra.clip ?? err.extra.marker ?? 0) });
}

/** The plain words for a citation the server refused (rule 2): which one, and what to do. */
function refusal(err: ApiError, cited: (n: number) => string): string {
  const number = Number(err.extra.citation ?? err.extra.marker ?? 0);
  const reason = String(err.extra.reason ?? "");
  if (reason === "unused_citation" || reason === "unknown_marker") return w("opinion.marker_refused", { cited: cited(number) });
  if (number > 0) return w("opinion.cite_refused", { cited: cited(number) });
  return w("opinion.cite_failed");
}
const AUTOSAVE_MS = 5000;
/** Saves still on their way from a question that has been left: coming back waits for them. */
const leaving = new Map<string, Promise<void>>();
/** Words that could not be saved on the way out, kept (in memory only) for the return to their question. Forgotten
 * with the screen's other memory when the person changes (`generation`). */
const drafts = new Map<string, { fields: Fields; version: number; generation: number }>();
const draftOf = (key: string) => (drafts.get(key)?.generation === cacheGeneration() ? drafts.get(key) : undefined);
// Closing the tab while such words are held asks first.
window.addEventListener("beforeunload", (e) => {
  if ([...drafts.keys()].some(draftOf)) e.preventDefault();
});
const ISSUE_TYPES = new Set([
  "uncited_fact",
  "loaded_language",
  "outside_expertise",
]);

const fieldsOf = (o: OpinionOut | null): Fields => ({
  body: o?.body ?? "",
  refs: o?.citation_refs ?? [],
  clips: (o?.clip_refs ?? []).map((c) => (c.caption ? { clip_id: c.clip_id, caption: c.caption } : { clip_id: c.clip_id })),
  view: o?.view ?? null,
  provisional: o?.provisional ?? false,
  test: o?.test_text ?? "",
});
/** Why the guidance card uses the dates it does. A day the address itself named needs no reason. */
const DATES_FROM = {
  period: "opinion.guidance_from.period",
  case: "opinion.guidance_from.case",
  question: "opinion.guidance_from.question",
  event: "opinion.guidance_from.event",
  entry: "opinion.guidance_from.entry",
} as const;
const dateOf = (iso: string, withTime = false) => (withTime ? formatMoment(iso, undefined) : formatDay(iso, undefined));

export function Opinion() {
  const { caseId = "" } = useParams();
  return (
    <WithQuestion caseId={caseId}>
      {(chosen) => (
        <Loader key={chosen.current.id} caseId={caseId} chosen={chosen} />
      )}
    </WithQuestion>
  );
}

function Loader({ caseId, chosen }: { caseId: string; chosen: Chosen }) {
  const [failedReads, setFailedReads] = useState(0); // a failed re-read keeps what is shown, and says nothing
  const found = useResource(
    async () => {
      await leaving.get(`${caseId}/${chosen.current.id}`);
      return unwrap(
        api.GET("/v1/cases/{case_id}/questions/{question_id}/workspace", {
          params: { path: { case_id: caseId, question_id: chosen.current.id } },
        }),
      ).catch((err: unknown) => {
        setFailedReads((n) => n + 1);
        throw err;
      });
    },
    [caseId, chosen.current.id],
  );
  if (found.error)
    return (
      <div className="av-page">
        <LoadError onRetry={found.reload} />
      </div>
    );
  if (!found.data)
    return (
      <div className="av-page">
        <Loading />
      </div>
    );
  return <Editor caseId={caseId} chosen={chosen} space={found.data} reload={found.reload} failedReads={failedReads} />;
}

function Editor({
  caseId,
  chosen,
  space,
  reload,
  failedReads,
}: {
  caseId: string;
  chosen: Chosen;
  space: Workspace;
  /** Reads the workspace again; the open opinion stays as it is. */
  reload: () => void;
  failedReads: number;
}) {
  const questionId = chosen.current.id;
  const previous = chosen.all[chosen.all.findIndex((q) => q.id === questionId) - 1];
  const question = chosen.current;
  const navigate = useNavigate();
  // Clips (decision 0040): saved clips sit beside the text and can be placed between its paragraphs.
  const clipList = useWriteClips(caseId);
  const prose = useRef<ProseWithFiguresHandle>(null);
  const paraRef = space.question.para_ref ?? question.para_ref;
  const key = `${caseId}/${questionId}`;
  const [draft] = useState(() => draftOf(key));
  const [fields, setFields] = useState(() => draft?.fields ?? fieldsOf(space.opinion));
  const [issues, setIssues] = useState<Schemas["LintIssueOut"][]>(
    space.opinion?.lint ?? [],
  );
  const [checks, setChecks] = useState<Schemas["LintCheck"][]>(space.checks ?? []);
  // Checks the model was asked to make and could not: said plainly, never shown as passed.
  const [notRun, setNotRun] = useState<string[]>(space.not_run ?? []);
  const [asking, setAsking] = useState(false); // the model is being asked about the saved words (U-048)
  const [status, setStatus] = useState<Status>(draft ? "unsaved" : "saved");
  const [message, setMessage] = useState<string | null>(null);
  const [stale, setStale] = useState<{ saved: OpinionOut | null } | null>(null);
  const [dismissing, setDismissing] = useState<Schemas["LintIssueOut"] | null>(
    null,
  );
  const [opinionId, setOpinionId] = useState(space.opinion?.id ?? null);
  const [showVersions, setShowVersions] = useState(false);
  const [versions, setVersions] = useState<Schemas["OpinionVersion"][] | null>(
    null,
  );
  const [current, setCurrent] = useState(space.opinion?.version ?? 0);
  const [tick, setTick] = useState(0);
  const [ownTest, setOwnTest] = useState(Boolean(space.opinion?.test_text));
  const [savedBody, setSavedBody] = useState(space.opinion?.body ?? "");
  const [changedRefs, setChangedRefs] = useState<number[]>(
    space.opinion?.changed_citations ?? [],
  );

  // Flag `verify_at_cite`: findings not checked yet are offered too and checked when they are cited. If the
  // flags cannot be read the picker is as it was.
  const flags = useResource(
    () => unwrap(api.GET("/v1/feature-flags")).then((r) => r.flags[VERIFY_AT_CITE] === true).catch(() => false),
    [],
  );
  const [finding, setFinding] = useState<Finding | null>(null);
  const [done, setDone] = useState<string[]>([]);
  const unchecked = flags.data === true ? (space.suggested ?? []).filter((s) => !done.includes(s.fact_id)) : [];

  // The page of each cited fact, from everything this screen has been told; what the box calls a citation.
  const pages = useRef(new Map<string, number>());
  for (const f of [...space.chips, ...space.unlinked, ...(space.suggested ?? [])]) pages.current.set(f.page_id, f.page_no).set(f.fact_id, f.page_no);
  learnPages(pages.current, space.opinion);
  const labelOf = (refs: Citation[]) => (n: number) => {
    const ref = refs[n - 1];
    if (!ref) return undefined;
    // A cited copy the screen was not told about (the fact has since moved) goes by the fact's page now.
    const page = pages.current.get(ref.page_id) ?? pages.current.get(ref.fact_id);
    // The same fact listed twice is told apart by its turn, so each keeps its own number.
    const turn = refs.slice(0, n - 1).filter((r) => r.fact_id === ref.fact_id).length;
    return {
      words: page === undefined ? w("opinion.cited_unknown", { number: n }) : w("opinion.cited_page", { page }),
      fact: turn ? `${ref.fact_id}#${turn}` : ref.fact_id,
    };
  };
  const citedAs = (n: number, refs: Citation[] = latest.current.refs) => labelOf(refs)(n)?.words ?? `${n}`;

  const latest = useRef(fields);
  latest.current = fields;
  const version = useRef(draft?.version ?? space.opinion?.version ?? 0);
  const changed = useRef(draft ? 1 : 0);
  const saved = useRef(0);
  const running = useRef<Promise<void> | null>(null); // the save on its way, if any
  const stoppedAt = useRef<number | null>(null);
  const failedAt = useRef<number | null>(null); // the change whose save last failed
  const gone = useRef(false);
  const path = { case_id: caseId, question_id: questionId };

  const adopt = (o: OpinionOut) => {
    learnPages(pages.current, o);
    version.current = o.version;
    setCurrent(o.version);
    setOpinionId(o.id);
    setSavedBody(o.body);
    setIssues(o.lint ?? []);
    setChecks(o.checks ?? []);
    setNotRun(o.not_run ?? []);
    setChangedRefs(o.changed_citations ?? []);
    chosen.refresh();
  };

  const lintAgain = async () => {
    if (!version.current) return;
    setAsking(true);
    try {
      const state = await unwrap(
        api.POST(
          "/v1/cases/{case_id}/questions/{question_id}/opinion/lint",
          { params: { path } },
        ),
      );
      setIssues(state.open_issues);
      setChecks(state.checks);
      setNotRun(state.not_run ?? []);
    } catch {
      /* the checks are only advice; the next save brings them back */
    } finally {
      setAsking(false);
    }
  };

  const retry = useRef<number | undefined>(undefined);

  const put = async (): Promise<void> => {
    const mark = changed.current;
    const f = latest.current;
    setStatus("saving");
    try {
      const out = await unwrap(
        api.PUT("/v1/cases/{case_id}/questions/{question_id}/opinion", {
          params: { path: { case_id: caseId, question_id: questionId } },
          body: {
            body: f.body,
            citation_refs: f.refs,
            clip_refs: f.clips,
            view: space.views.some((v) => v.code === f.view) ? f.view : null,
            provisional: f.provisional,
            test_text: f.test || null,
          },
          headers: ifMatch(versionTag(version.current)),
        }),
      );
      adopt(out);
      saved.current = mark;
      setMessage(null);
      setStatus(changed.current === mark ? "saved" : "unsaved");
    } catch (err) {
      if (err instanceof ApiError && err.code === "stale") {
        const theirs = (err.extra.saved as OpinionOut | null) ?? null;
        learnPages(pages.current, theirs);
        setStale({ saved: theirs });
        setStatus("unsaved");
      } else if (err instanceof ApiError && err.status === 422) {
        stoppedAt.current = mark;
        setMessage(refusal(err, (n) => citedAs(n, f.refs)));
        setStatus("stopped");
      } else if (err instanceof ApiError && err.status === 409 && err.code.startsWith("clip_")) {
        stoppedAt.current = mark;
        setMessage(clipRefusal(err));
        setStatus("stopped");
      } else {
        setMessage(errorMessage(err, { invalid: "write.opinion.cite_failed" }));
        setStatus("failed");
        failedAt.current = mark;
        window.clearTimeout(retry.current);
        if (!gone.current) retry.current = window.setTimeout(() => setTick((n) => n + 1), AUTOSAVE_MS); // clock, not data: tries the save again, reads nothing
      }
    }
    if (changed.current !== saved.current && !stale) setTick((n) => n + 1);
  };

  /** Saves what has not been saved; asked while a save is on its way, it saves the rest after it. */
  const save = useCallback(async (): Promise<void> => {
    if (running.current) return running.current.then(() => save());
    if (saved.current === changed.current || stoppedAt.current === changed.current) return;
    running.current = put().finally(() => (running.current = null));
    return running.current;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [caseId, questionId]);

  // Leaving the question, however it is left, saves first (N-042); what cannot be saved is kept for the return.
  useEffect(() => {
    drafts.delete(key);
    gone.current = false;
    const unload = (e: BeforeUnloadEvent) => {
      if (saved.current !== changed.current) e.preventDefault();
    };
    window.addEventListener("beforeunload", unload);
    return () => {
      window.removeEventListener("beforeunload", unload);
      gone.current = true;
      const generation = cacheGeneration();
      // A save that has just failed is not sent again at once: the words are held for the return.
      const attempt = failedAt.current === changed.current ? Promise.resolve() : save();
      leaving.set(
        key,
        attempt.then(() => {
          if (saved.current !== changed.current) drafts.set(key, { fields: latest.current, version: version.current, generation });
        }),
      );
    };
  }, [key, save]);

  // The retry after a failed save must not outlive the screen or the question it was for.
  useEffect(() => () => window.clearTimeout(retry.current), [caseId, questionId]);

  // Save five seconds after the last change (and again after a failure).
  useEffect(() => {
    if (changed.current === saved.current) return;
    const timer = setTimeout(() => void save(), AUTOSAVE_MS); // clock, not data: saves what was typed, reads nothing
    return () => clearTimeout(timer);
  }, [tick, save]);

  /** `typed` is what the box holds, when the change was made in the box. */
  const edit = (change: Partial<Fields>, typed?: string) => {
    const next = { ...latest.current, ...change };
    if (change.body !== undefined || change.refs !== undefined) {
      const caret = change.body !== undefined ? prose.current?.getBodyCaret() ?? null : null;
      const tidy = prune(next.body, next.refs);
      // The words are renumbered under the caret: keep it where the expert was working, not at the end of the box.
      const box = toShown(tidy.body, labelOf(tidy.refs));
      const was = typed ?? toShown(next.body, labelOf(next.refs));
      if (caret !== null && box !== was) {
        const before = toStored(was.slice(0, caret), labelOf(next.refs)).length;
        const kept = tidy.body.slice(0, pruneOffset(next.body, next.refs, before));
        prose.current?.placeCaret(box, toShown(kept, labelOf(tidy.refs)).length);
      }
      next.body = tidy.body;
      next.refs = tidy.refs;
    }
    setFields(next);
    latest.current = next;
    changed.current += 1;
    setStatus("unsaved");
    setTick((n) => n + 1);
  };

  const leave = async (e: React.FocusEvent) => {
    if (
      stale ||
      (e.relatedTarget as HTMLElement | null)?.closest(
        "[data-chips], [role=dialog]",
      )
    )
      return;
    const unsaved = changed.current !== saved.current;
    await save();
    if (unsaved) await lintAgain();
  };

  /** R2-08: a citation pasted from elsewhere (or brought back by undo) of a fact this question has is cited again. */
  const withPasted = (box: string, refs: Citation[]) => {
    const found = space.chips.filter((c) => !refs.some((r) => r.fact_id === c.fact_id) && cites(box, c.fact_id));
    return found.length ? [...refs, ...found.map(refTo)] : refs;
  };

  /** The fact added to this question's citations, once, and the marker that stands for it. */
  const cite = (refs: Citation[], chip: Pick<Schemas["Chip"], "fact_id" | "page_id" | "page_no" | "quote_verbatim" | "fact_version">) => {
    pages.current.set(chip.page_id, chip.page_no);
    const known = refs.findIndex((r) => r.fact_id === chip.fact_id);
    const next = known >= 0 ? refs : [...refs, refTo(chip)];
    return { refs: next, marker: `[[cite:${(known >= 0 ? known : next.length - 1) + 1}]]` };
  };

  const insert = (chip: Parameters<typeof cite>[1]) => {
    const { refs, marker } = cite(latest.current.refs, chip);
    const { body } = latest.current;
    if (adding?.body === body) {
      setAdding(null);
      edit({ body: `${body.slice(0, adding.at)} ${marker}${body.slice(adding.at)}`, refs });
      return;
    }
    if (prose.current) {
      // The text is in several boxes: the marker goes where the caret last was, in whichever box that is.
      latest.current = { ...latest.current, refs };
      prose.current.insertAtCaret(toShown(marker, labelOf(refs)));
      return;
    }
    edit({ body: latest.current.body + marker, refs }); // the text is not on screen yet: the marker goes at its end
  };

  /** The finding is checked (by the reader's route): cite it as the server now has it. */
  const cited = (fact: Checked, from: Finding) => {
    setDone((d) => [...d, from.fact_id]);
    setFinding(null);
    reload(); // the checked fact now has a chip, whether or not the save below works
    insert({ fact_id: fact.id, page_id: from.page_id, page_no: from.page_no, quote_verbatim: fact.value ?? from.value, fact_version: fact.version });
    void save();
  };

  /** U-004: link a checked fact to this question, then read the workspace again so it is a chip. */
  const linkToQuestion = async (factId: string) => {
    try {
      await unwrap(api.POST("/v1/cases/{case_id}/fact-links", { params: { path: { case_id: caseId } }, body: { fact_id: factId, question_id: questionId } }));
      setAllFacts(true); // facts run in page order: a late one would be behind "Show all"
      setLinked(factId);
      reload();
    } catch (err) {
      setMessage(errorMessage(err));
    }
  };
  const [allFacts, setAllFacts] = useState(false);
  const [linked, setLinked] = useState<string | null>(null);
  const linkedChip = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!linkedChip.current) return; // not read back yet
    linkedChip.current.scrollIntoView?.({ block: "nearest" });
    setLinked(null);
  }, [linked, space.chips]);
  // A scroll only follows the link that asked for it: it lapses if the list is narrowed, or the read fails.
  useEffect(() => setLinked(null), [failedReads]);
  const showAllFacts = (all: boolean) => {
    if (!all) setLinked(null);
    setAllFacts(all);
  };

  // U-062: "Add the page" opens the fact list on that page, with the caret at the end of the sentence.
  const [pageFilter, setPageFilter] = useState<number | null>(null);
  const factsTitle = useRef<HTMLHeadingElement>(null);
  const onPage = <T extends { page_no: number }>(list: T[]) => (pageFilter === null ? list : list.filter((f) => f.page_no === pageFilter));
  // Where the next fact clicked is to go: the end of the sentence "Add the page" was pressed on. It lapses once
  // the words change.
  const [adding, setAdding] = useState<{ at: number; body: string } | null>(null);
  const [added, setAdded] = useState<{ page: number; fact: string } | null>(null);
  const [moved, setMoved] = useState(false);
  const addPage = (issue: Schemas["LintIssueOut"]) => {
    const { body, refs } = latest.current;
    // The warning's place is in the saved words (R3-01): find that sentence in the words as they are now.
    const from = issue.sentence_start ?? 0;
    const sentence = savedBody.slice(from, issue.sentence_end ?? savedBody.length);
    const found = body === savedBody ? from : body.indexOf(sentence);
    const lost = found < 0 || (body !== savedBody && found !== body.lastIndexOf(sentence));
    setAdded(null);
    setMoved(lost);
    if (lost) {
      setAdding(null);
      return;
    }
    const end = found + sentence.length;
    const at = /[.!?]/.test(body[end - 1] ?? "") ? end - 1 : end;
    const page = typedPage(issue.words);
    setAdding({ at, body });
    if (!page) {
      // No page to look up: land on the sentence in the marked copy, and say what to click.
      goToSentence(issue);
      return;
    }
    setLinked(null);
    setPageFilter(Number(page));
    const [only, more] = space.chips.filter((c) => c.page_no === Number(page));
    // One checked fact on that page: that is the page to add.
    if (only && !more) {
      setAdding(null);
      const { refs: next, marker } = cite(refs, only);
      // "(page 214)" typed by hand becomes the citation itself; otherwise it goes at the end of the sentence.
      const typed = body.indexOf(`(${issue.words})`, found);
      edit({
        refs: next,
        body:
          typed >= 0 && typed < end
            ? body.slice(0, typed) + marker + body.slice(typed + issue.words.length + 2)
            : `${body.slice(0, at)} ${marker}${body.slice(at)}`,
      });
      setAdded({ page: only.page_no, fact: only.value });
      return;
    }
    factsTitle.current?.focus();
    factsTitle.current?.scrollIntoView?.({ block: "center" });
  };
  // A "Fix it" link may name a sentence (?sentence=n): land on it, once.
  const [params] = useSearchParams();
  useEffect(() => {
    const wanted = params.get("sentence");
    const issue = wanted === null ? undefined : (space.opinion?.lint ?? []).find((i) => i.sentence_index === Number(wanted));
    if (issue?.sentence_start == null) return;
    goToSentence(issue);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // The dates the server looked the guidance up for, and where each came from (WRONG-014).
  const guidanceDates = space.guidance_dates ?? [];
  const oneDay = guidanceDates.length === 0 || (guidanceDates.length === 1 && guidanceDates[0]!.start === guidanceDates[0]!.end);
  const guidanceEntry = (g: Schemas["WorkspaceGuidance"]) => (
    <div key={`${g.code} ${g.version_label}`}>
      <p>
        {g.url ? <a href={g.url}>{g.title}</a> : g.title}
        <br />
        <span className="av-muted">{g.source}</span>
      </p>
      <span className="av-write-badge">
        {oneDay
          ? w("opinion.guidance_force")
          : g.in_force_to
            ? w("opinion.guidance_force_until", { start: dateOf(g.in_force_from), end: dateOf(g.in_force_to) })
            : w("opinion.guidance_force_from", { start: dateOf(g.in_force_from) })}
      </span>
    </div>
  );
  // The server sets apart what matches no asked question (N-036).
  const otherGuidance = space.other_guidance ?? [];
  const chipFor = (n: number) =>
    space.chips.find((c) => c.fact_id === latest.current.refs[n - 1]?.fact_id);
  const recite = (n: number) => {
    const found = chipFor(n);
    if (!found) return;
    const refs = latest.current.refs.map((r, i) =>
      i === n - 1
        ? {
            fact_id: found.fact_id,
            page_id: found.page_id,
            quote_verbatim: found.quote_verbatim,
            fact_version: found.fact_version,
          }
        : r,
    );
    edit({ refs });
    void save();
  };

  const keepSaved = () => {
    const mine = stale?.saved;
    setStale(null);
    if (mine) {
      adopt(mine);
      setFields(fieldsOf(mine));
      saved.current = changed.current;
      setStatus("saved");
    }
  };
  const keepMine = () => {
    version.current = stale?.saved?.version ?? 0;
    setStale(null);
    setTick((n) => n + 1);
    void save();
  };

  const loadVersions = useCallback(async () => {
    if (!opinionId) return setVersions([]);
    try {
      const out = await unwrap(
        api.GET("/v1/cases/{case_id}/opinions/{opinion_id}/versions", {
          params: { path: { case_id: caseId, opinion_id: opinionId } },
        }),
      );
      learnPages(pages.current, out);
      setVersions(out.versions);
    } catch (err) {
      setMessage(errorMessage(err));
    }
  }, [caseId, opinionId]);
  useEffect(() => {
    if (showVersions) void loadVersions();
  }, [showVersions, loadVersions, current]);

  const restore = async (n: number) => {
    try {
      const out = await unwrap(
        api.POST(
          "/v1/cases/{case_id}/opinions/{opinion_id}/versions/{version_no}/restore",
          {
            params: {
              path: { case_id: caseId, opinion_id: opinionId!, version_no: n },
            },
            headers: ifMatch(versionTag(version.current)),
          },
        ),
      );
      adopt(out);
      setFields(fieldsOf(out));
      saved.current = changed.current;
      setStatus("saved");
      setMessage(w("opinion.restored"));
    } catch (err) {
      setMessage(errorMessage(err, { stale: "write.points.stale" }));
    }
  };

  const dismiss = async (issue: Schemas["LintIssueOut"], reason: string) => {
    try {
      await unwrap(
        api.PATCH("/v1/cases/{case_id}/lint-issues/{issue_id}", {
          params: { path: { case_id: caseId, issue_id: issue.id } },
          body: { dismissed_reason: reason },
        }),
      );
      const state = await unwrap(
        api.GET("/v1/cases/{case_id}/questions/{question_id}/opinion/lint", {
          params: { path: { case_id: caseId, question_id: questionId } },
        }),
      );
      setIssues(state.open_issues);
      setChecks(state.checks);
      setNotRun(state.not_run ?? []);
      setDismissing(null);
    } catch (err) {
      setMessage(errorMessage(err));
    }
  };

  /** A figure's Open page: what is typed is saved first, then the reader opens at the page the clip was cut from. */
  const openPage = async (page: number) => {
    await save();
    navigate(screenPath("reader", { caseId, params: { page: String(page) } }) ?? `/cases/${caseId}/read/${page}`);
  };

  const open = issues;
  // The words have changed, or are being looked at: the old ticks would be about other words.
  const checking = asking || status === "unsaved" || status === "saving";
  const sides = space.points.sides;
  return (
    <ClipPlacingProvider>
    <div className="av-page av-page--wide av-stack">
      <h2 className="av-visually-hidden">{w("opinion.title")}</h2>
      <QuestionTabs caseId={caseId} chosen={chosen} screen="opinion" />
      <div className="av-write-split">
        <aside className="av-stack" data-chips>
          <section className="av-card" aria-labelledby="chips-title" data-chips>
            <h3 id="chips-title" ref={factsTitle} tabIndex={-1}>
              {w("opinion.facts", { number: question.number })}
            </h3>
            <p className="av-muted">{w("opinion.facts_hint")}</p>
            {space.chips.length === 0 && (
              <p className="av-muted">{w("opinion.facts_empty")}</p>
            )}
            {pageFilter !== null && (
              <div className="av-stack">
                <p>{w(onPage(space.chips).length > 0 ? "opinion.page_facts" : "opinion.page_none", { page: pageFilter })}</p>
                <Button variant="quiet" onClick={() => { setLinked(null); setPageFilter(null); }}>{w("opinion.all_facts")}</Button>
              </div>
            )}
            <ShortList items={onPage(space.chips)} first={8} open={[allFacts, showAllFacts]}>
              {(chip) => (
                <button key={chip.fact_id} ref={chip.fact_id === linked ? linkedChip : undefined} type="button" className="av-write-chip" onClick={() => insert(chip)}>
                  <span>{chip.value}</span>
                  <PageRef page={chip.page_no} />
                </button>
              )}
            </ShortList>
          </section>
          {unchecked.length > 0 && (
            <Disclosure title={w("opinion.unchecked")} count={unchecked.length} startOpen>
              <p className="av-muted">{w("opinion.unchecked_hint")}</p>
              <ShortList items={unchecked} first={5}>
                {(f) => (
                  <button key={f.fact_id} type="button" className="av-write-chip" onClick={() => setFinding(f)}>
                    <span>{f.value}</span>
                    <PageRef page={f.page_no} />
                  </button>
                )}
              </ShortList>
            </Disclosure>
          )}
          <Disclosure title={w("opinion.clips")} count={clipList.tray.length} region={false} className="av-write-clips">
            <div className="av-write-scroll">
              <ClipsPanel clips={clipList.tray} loadImage={clipList.loadImage} />
            </div>
          </Disclosure>
          {space.unlinked.length > 0 && (
            <Disclosure title={w("opinion.unlinked")} count={onPage(space.unlinked).length}>
              {onPage(space.unlinked).length === 0 && <p className="av-muted">{w("opinion.page_empty")}</p>}
              <ShortList items={onPage(space.unlinked)} first={5} as="ul" className="av-write-list">
                {(f) => (
                  <li key={f.fact_id} className="av-write-item av-stack">
                    <div className="av-write-item__head">
                      <span>{f.value}</span>
                      <PageRef page={f.page_no} />
                    </div>
                    <Button variant="secondary" onClick={() => linkToQuestion(f.fact_id)}>{w("opinion.use_fact")}</Button>
                  </li>
                )}
              </ShortList>
            </Disclosure>
          )}
          {finding && (
            <CheckAndCite
              caseId={caseId}
              finding={finding}
              canCheck={space.can_check ?? false}
              onChecked={cited}
              onStale={reload}
              onSetAside={(f) => {
                setDone((d) => [...d, f.fact_id]);
                setFinding(null);
              }}
              onClose={() => setFinding(null)}
            />
          )}
          {space.guidance.length + otherGuidance.length + guidanceDates.length > 0 && space.guidance_on && (
            <section
              className="av-card av-stack"
              aria-labelledby="guidance-title"
            >
              <h3 id="guidance-title">
                {guidanceDates.length > 1
                  ? w("opinion.guidance_spans")
                  : oneDay
                    ? w("opinion.guidance", { date: dateOf(space.guidance_on) })
                    : w("opinion.guidance_span", { start: dateOf(guidanceDates[0]!.start), end: dateOf(guidanceDates[0]!.end) })}
              </h3>
              {guidanceDates.map((d) => {
                if (d.source === "asked") return null;
                const why = w(DATES_FROM[d.source]);
                return (
                  <p key={d.source}>
                    {guidanceDates.length === 1
                      ? why
                      : d.start === d.end
                        ? w("opinion.guidance_day_from", { date: dateOf(d.start), why })
                        : w("opinion.guidance_span_from", { start: dateOf(d.start), end: dateOf(d.end), why })}
                  </p>
                );
              })}
              {space.guidance.length + otherGuidance.length === 0 && <p>{w("opinion.guidance_none")}</p>}
              {space.guidance.map(guidanceEntry)}
              {otherGuidance.length > 0 && (
                <div className="av-stack">
                  <h4>{w(oneDay ? "opinion.other_guidance" : "opinion.other_guidance_span", { count: otherGuidance.length })}</h4>
                  {otherGuidance.map(guidanceEntry)}
                </div>
              )}
            </section>
          )}
          <section className="av-card av-stack" aria-labelledby="points-title">
            <SectionIcon glyph="flag" />
            <h3 id="points-title">{w("opinion.points")}</h3>
            <p>
              {sides
                .map((s) =>
                  w("opinion.points_summary", {
                    side: s.label,
                    count: s.count,
                  }),
                )
                .join(" · ")}
              {space.points.differ > 0 &&
                ` · ${w("opinion.points_differ", { count: space.points.differ })}`}
            </p>
            <Link to={`/cases/${caseId}/points?q=${questionId}`}>
              {w("opinion.points_open")}
            </Link>
          </section>
        </aside>

        <div className="av-stack" onBlur={(e) => void leave(e)}>
          <div>
            <p className="av-muted">
              <KindBadge header={space.question} />{" "}
              {paraRef && (
                <span>{w("opinion.from_paragraph", { ref: paraRef })}</span>
              )}
            </p>
            <h3 className="av-write-question">{question.confirmed_text ?? question.text_verbatim}</h3>
          </div>
          {message && (
            <Notice
              tone={status === "failed" || status === "stopped" ? "error" : "info"}
            >
              <p>{message}</p>
            </Notice>
          )}
          {changedRefs.length > 0 && (
            <Notice tone="warning">
              {changedRefs.map((n) => (
                <div key={n} className="av-stack">
                  <p>{w("opinion.changed_since_cited", { cited: citedAs(n) })}</p>
                  {chipFor(n) && (
                    <Button variant="secondary" onClick={() => recite(n)}>
                      {w("opinion.recite", { cited: citedAs(n) })}
                    </Button>
                  )}
                </div>
              ))}
            </Notice>
          )}
          <section className="av-card av-write-paper">
            <div>
              {!clipList.loaded && hasClipMarker(fields.body) ? (
                <Loading />
              ) : (
                <ProseWithFigures
                  ref={prose}
                  sectionKey="opinion"
                  label={w("opinion.editor")}
                  body={toShown(fields.body, labelOf(fields.refs))}
                  clipRefs={fields.clips}
                  onChange={(box, clips) => {
                    const refs = withPasted(box, latest.current.refs);
                    edit({ body: toStored(box, labelOf(refs)), refs, clips }, box);
                  }}
                  clips={clipList.all}
                  loadImage={clipList.loadImage}
                  onOpenPage={(page) => void openPage(page)}
                  renderText={(part) => (
                    <DictationBar
                      hideOwnWords
                      caseId={caseId}
                      context="opinion"
                      label={part.ordinal === 0 ? w("opinion.editor") : w("opinion.editor_part", { number: part.ordinal + 1 })}
                      value={part.value}
                      onChange={part.onChange}
                      onFocus={part.onFocus}
                      textareaRef={part.textRef}
                      rows={part.count > 1 ? 5 : 10}
                    />
                  )}
                />
              )}
            </div>
            <p className="av-muted">{w("opinion.yours_only")}</p>
          </section>

          <FlaggedCopy
            body={savedBody}
            issues={open}
            label={labelOf(latest.current.refs)}
          />

          <div className="av-write-columns">
            {space.views.length > 0 && (
              <section className="av-card av-stack">
                <h3 className="av-visually-hidden">{w("opinion.view")}</h3>
                <ChoicePills
                  label={w("opinion.view")}
                  value={fields.view}
                  onChange={(view) => {
                    edit({ view });
                    void save();
                  }}
                  options={space.views.map((v) => ({ value: v.code, label: v.label }))}
                />
              </section>
            )}
            <section className="av-card av-stack">
              <h3>{w("opinion.test")}</h3>
              <PackText text={space.legal_test} />
              {ownTest ? (
                <div>
                  <label className="av-field__label" htmlFor="test-text">
                    {w("opinion.test")}
                  </label>
                  <textarea
                    id="test-text"
                    className="av-textarea"
                    rows={4}
                    value={fields.test}
                    onChange={(e) => edit({ test: e.target.value })}
                  />
                </div>
              ) : (
                <button type="button" className="av-text-link av-write-linkbutton" onClick={() => setOwnTest(true)}>
                  {w("opinion.test_own")}
                </button>
              )}
              <Checkbox
                label={w("opinion.provisional")}
                checked={fields.provisional}
                onChange={(e) => edit({ provisional: e.target.checked })}
              />
            </section>
          </div>

          <section className="av-card av-stack" aria-labelledby="checks-title">
            <h3 id="checks-title">{w("opinion.checks")}</h3>
            {open.map((issue) => (
              <div key={issue.id} className="av-write-item__head">
                <p>
                  {w(
                    ISSUE_TYPES.has(issue.type)
                      ? (`opinion.issue.${issue.type}` as "opinion.issue.uncited_fact")
                      : "opinion.issue.other",
                    { words: readable(issue.words, labelOf(fields.refs)) },
                  )}
                </p>
                {issue.type === "uncited_fact" && typedPage(issue.words) && <p>{w("opinion.typed_page")}</p>}
                {issue.type === "uncited_fact" && issue.sentence_start != null && (
                  <Button variant="secondary" onClick={() => addPage(issue)}>
                    {w("opinion.add_page")}
                  </Button>
                )}
                <Button
                  variant="secondary"
                  onClick={() => setDismissing(issue)}
                >
                  {w("opinion.issue_dismiss")}
                </Button>
              </div>
            ))}
            <div role="status">
              {adding && adding.body === fields.body && <p>{w("opinion.choose_fact")}</p>}
              {moved && <p>{w("opinion.sentence_changed")}</p>}
              {added && <p>{w("opinion.added_page", added)}</p>}
            </div>
            {notRun.length > 0 && (
              <Notice tone="warning">
                <p>{w("opinion.check_not_run")}</p>
              </Notice>
            )}
            {checking && <p className="av-muted" role="status">{w("opinion.checking")}</p>}
            {!checking && !savedBody.trim() && open.length === 0 && notRun.length === 0 && !checks.some((c) => c.passed) && (
              <p className="av-muted">{w("opinion.checks_waiting")}</p>
            )}
            {(checking ? [] : checks)
              .filter((c) => c.passed && c.type in PASSED_WORDS)
              .map(({ type }) => [type, PASSED_WORDS[type]!] as const)
              .map(([type, key]) => (
                <p key={type} className="av-write-pass">
                  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                    <path d="M5 12l5 5 9-10" />
                  </svg>
                  {w(key)}
                </p>
              ))}
          </section>

          <div className="av-write-footer av-write-footer--between">
            <p className="av-muted">{w(space.views.length > 0 ? "opinion.rule_view" : "opinion.rule_words")}</p>
            <p role="status" className="av-muted">
              <span>{status === "saving"
                ? w("opinion.saving")
                : status === "saved"
                  ? w("opinion.saved")
                  : status === "failed"
                    ? w("opinion.save_failed")
                    : status === "stopped"
                      ? w("opinion.save_stopped")
                      : w("opinion.unsaved")}</span>
              {chosen.progress && (
                <>
                  {" · "}
                  <span>
                    {w("opinion.answered", {
                      answered: chosen.progress.answered,
                      total: chosen.progress.total,
                    })}
                  </span>
                </>
              )}
              {" · "}
              <button type="button" className="av-text-link av-write-linkbutton" aria-expanded={showVersions} onClick={() => setShowVersions((v) => !v)}>
                {w("opinion.versions")}
              </button>
            </p>
            {previous && (
              <LinkButton variant="secondary" to={`/cases/${caseId}/opinion?q=${previous.id}`}>
                {w("opinion.previous")}
              </LinkButton>
            )}
            {chosen.next ? (
              <LinkButton arrow to={`/cases/${caseId}/opinion?q=${chosen.next.id}`}>
                {w("opinion.next")}
              </LinkButton>
            ) : (
              <>
                <LinkButton arrow to={screenPath("S16", { caseId }) ?? `/cases/${caseId}/report`}>
                  {w("opinion.go_report")}
                </LinkButton>
                <LinkButton variant="secondary" to={`/cases/${caseId}/points?q=${questionId}`}>
                  {w("opinion.back_to_points")}
                </LinkButton>
              </>
            )}
          </div>

          {showVersions && (
            <section
              className="av-card av-stack"
              aria-labelledby="versions-title"
            >
              {/* It opens below the fold: focus brings it into view. */}
              <h3 id="versions-title" tabIndex={-1} ref={focusOnOpen}>{w("opinion.versions")}</h3>
              {versions && versions.length === 0 && (
                <p className="av-muted">{w("opinion.versions_empty")}</p>
              )}
              {versions?.map((v) => (
                <div key={v.version_no} className="av-write-item">
                  <p className="av-muted">
                    {w("opinion.version_item", {
                      number: v.version_no,
                      when: dateOf(v.saved_at, true),
                    })}
                  </p>
                  <p className="av-write-excerpt">{readable(hideClips(v.body), labelOf(v.citation_refs))}</p>
                  {v.version_no === current ? (
                    <p className="av-muted">{w("opinion.version_current")}</p>
                  ) : (
                    <Button
                      variant="secondary"
                      onClick={() => restore(v.version_no)}
                    >
                      {w("opinion.restore", { number: v.version_no })}
                    </Button>
                  )}
                </div>
              ))}
            </section>
          )}
        </div>
      </div>
      {dismissing && (
        <ReasonDialog
          title={w("opinion.dismiss_title")}
          label={w("opinion.dismiss_reason")}
          confirm={w("opinion.dismiss_confirm")}
          onConfirm={(reason) => dismiss(dismissing, reason)}
          onClose={() => setDismissing(null)}
        />
      )}
      {stale && (
        <StaleChoice
          draft={readable(latest.current.body, labelOf(latest.current.refs))}
          saved={stale.saved ? readable(stale.saved.body, labelOf(stale.saved.citation_refs)) : null}
          savedVersion={stale.saved?.version}
          onKeepMine={keepMine}
          onUseSaved={keepSaved}
          onClose={() => setStale(null)}
          words={{
            title: w("opinion.stale_title"),
            keepMine: w("opinion.stale_yours"),
            useSaved: w("opinion.stale_saved"),
          }}
        />
      )}
    </div>
    </ClipPlacingProvider>
  );
}

/** A pack's own short text: its headings as headings and its lines as paragraphs, never the markdown marks. */
function PackText({ text }: { text: string }) {
  return (
    <div className="av-write-test">
      {text.split("\n").filter((line) => line.trim()).map((line, i) => {
        const words = line.replace(/\*\*|__|`/g, "").trim();
        return words.startsWith("#") ? <h4 key={i}>{words.replace(/^#+\s*/, "")}</h4> : <p key={i}>{words}</p>;
      })}
    </div>
  );
}

/** The words for a check that passed, by the check's type (the server says which passed). */
const PASSED_WORDS: Record<string, "opinion.check_uncited_ok" | "opinion.check_loaded_ok" | "opinion.check_expertise_ok"> = {
  uncited_fact: "opinion.check_uncited_ok",
  loaded_language: "opinion.check_loaded_ok",
  outside_expertise: "opinion.check_expertise_ok",
};

/** The saved text read-only, with each sentence that has a check marked (citation markers shown as pages). */
function FlaggedCopy({ body, issues, label }: { body: string; issues: Schemas["LintIssueOut"][]; label: Label }) {
  const spans = issues
    .filter((i) => i.sentence_start != null && i.sentence_end != null && i.sentence_end <= body.length)
    .map((i) => [i.sentence_start as number, i.sentence_end as number] as const)
    .sort((a, b) => a[0] - b[0]);
  const plain = (text: string) => readable(hideClips(text), label);
  if (spans.length === 0) {
    if (!body.includes("[[cite:")) return null;
    return (
      <section className="av-card" aria-label={w("opinion.readable_copy")}>
        <p className="av-write-copy">{plain(body)}</p>
      </section>
    );
  }
  const parts: React.ReactNode[] = [];
  let at = 0;
  for (const [start, end] of spans) {
    if (start < at) continue;
    if (start > at) parts.push(<span key={`t${at}`}>{plain(body.slice(at, start))}</span>);
    parts.push(<mark key={`m${start}`} id={`flagged-${start}`} tabIndex={-1} className="av-write-flagged">{plain(body.slice(start, end))}</mark>);
    at = end;
  }
  if (at < body.length) parts.push(<span key={`t${at}`}>{plain(body.slice(at))}</span>);
  return (
    <section className="av-card" aria-label={w("opinion.flagged_copy")}>
      <p className="av-write-copy">{parts}</p>
    </section>
  );
}
