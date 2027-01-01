// Screen 09, Reading. The expert reads the page and marks it read; only then does the server release
// the suggestions (blind read, rule 3: the page asks for them after the read and shows none on a 423).
// Every action sends the version it loaded (If-Match). The server decides; this screen shows.
import { createPortal } from "react-dom";
import { useCallback, useEffect, useRef, useState, type CSSProperties, Fragment } from "react";
import { Link, Navigate, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useCaseFrame } from "../../foundation/lib/caseFrame";
import { forgetPage, pageImage } from "../../foundation/lib/pageImageCache";
import { errorAction, errorMessage, type ErrorAction } from "../../foundation/lib/errors";
import { useResource, type Resource } from "../../foundation/lib/useResource";
import { api, ApiError, ifMatch, unwrap, type Schemas } from "../../foundation/platform-client";
import { Button, LoadError, Loading, Menu, MenuItem as MenuRow, MenuLink, MenuSection, Notice, PageRef, ProgressBar, SplitDivider, turnBy, usePageView, ZOOM_MAX, ZOOM_MIN, ZOOM_STEP, SegmentedControl, LinkButton, Checkbox, Dialog } from "../../foundation/ui";
import { casePath, count, periodRange, sourceLabel } from "./data";
import { dateFieldKey, suggestTimelineDate } from "./timelineDate";
import { allowed, editableFields, FactCard, fieldTypes } from "./FactCard";
import { FactList } from "./FactList";
import { caseProgressChanged } from "../../foundation/lib/caseProgress";
import { loadSplitPct, MAX_SPLIT_PCT, MIN_SPLIT_PCT, saveSplitPct } from "./splitPane";
import { BundleSearch, SearchMarks } from "./BundleSearch";
import { Highlights, UnsureMarks } from "./Highlights";
import { MatchMarks, useMatchMarks } from "./MatchMarks";
import { useFocusChoice, useFocusOn } from "../../foundation/lib/focus";
import { screenPath } from "../../foundation/lib/screens";
import { checkLink, checkPart, nextEntry, orderLink, PAGE_ORDER } from "./entryLinks";
import { MyNotes } from "./MyNotes";
import { NoPages } from "./NoPages";
import { AgainstDialog } from "./AgainstDialog";
import { ClipDraw, ClipMarks } from "./ClipDraw";
import { ClipsTray } from "./ClipsTray";
import { forgetClipImages, saveClip, useClips, useLastAsked, useOnReturn, type Clip, type Rect } from "./clips";
import { PageImage } from "./PageImage";
import { PageStrip } from "./PageStrip";
import { Counts, FactChoices, PagePanel, PageStatus, stateWords, usePageReview, useReadingState } from "./progressive";
import { noteRead, useBundlePages } from "./bundlePages";
import { loadSearch, loadTools, saveSearch, saveTools, type SearchResult, type Tools } from "./search";
import { loadStripHidden, loadView, saveStripHidden, saveView, loadSaveKeys, setSaveKeys } from "./viewer";
import { inPageOrder, TypedWordToggles, WordToggles, type PageWord } from "./WordPicker";
import { foundWords, useOpenedEntry, Why } from "./Why";
import { w, type WordKey } from "./words";
import { ChevronIcon, ClipIcon, EyeIcon, SidebarIcon, FindIcon, FullScreenIcon, SlidersIcon, TickIcon, TurnIcon, DotsIcon, TurnLeftIcon, UpsideDownIcon, UndoIcon, FitWidthIcon, WholePageIcon, TwoPagesIcon, ClearerCopyIcon, NotPatientIcon, KeyboardIcon } from "./icons";


type Fact = Schemas["FactOut"];
const VERIFY_AT_CITE = "verify_at_cite";

/** The finding whose row is open: the one chosen, else (unless findings are checked when cited) the first not yet checked. */
const openFact = (facts: Fact[] | null, focus: string | null, cite: boolean) =>
  facts?.find((f) => f.id === focus) ?? (cite ? null : (facts?.find((f) => f.status === "suggested") ?? facts?.[0] ?? null));
type Action = "correct" | "not_right" | "edit";

/** Why a check, or taking one back, was refused, where the server gives a reason of its own. */
function refusal(error: unknown): string {
  const code = error instanceof ApiError ? error.code : null;
  if (code === "fact_relied_on" || code === "undo_first" || code === "nothing_to_undo") return w(`read.error.${code}`);
  if (code === "new_information") return w("state.new_information");
  return errorMessage(error);
}
type EditDraft = { id: string; text: string; words: string[]; fields: Record<string, string>; eventDate: string | null; misread: boolean };

type MoveDraft = { id: string; page: number; words: PageWord[] | null; chosen: string[]; problem: string | null; readFirst: boolean };

/** Only a checked fact whose page was read again: its old words may be gone. A marked suggestion still has its own. */
const mustChooseWords = (fact: Fact) => fact.needs_recheck === true && fact.status !== "suggested";

function fieldDraft(fact: Fact, pack: Schemas["CasePack"]): Record<string, string> {
  const out: Record<string, string> = {};
  for (const row of editableFields(fact, pack)) out[row.key] = row.value;
  return out;
}

/** What the page needs of the find bar, which lives above the pages: it stays on screen as the expert moves between them. */
interface Find {
  found: SearchResult | null;
  open: boolean;
  /** The element the bar is drawn into; each page puts it in its own slot. */
  host: HTMLElement;
  toggle: () => void;
}

export function Reader() {
  const { pageNo } = useParams();
  const { item } = useCaseFrame();
  const caseId = item.id;
  const navigate = useNavigate();
  // Finding words is held for the visit, from page to page (each page remounts, the bar does not).
  const [found, setFound] = useState<SearchResult | null>(() => loadSearch(caseId));
  const [open, setOpen] = useState(found !== null);
  const [focusFind, setFocusFind] = useState(false);
  const [host] = useState(() => document.createElement("div"));
  const n = Number(pageNo);
  if (!pageNo) return <StartReading caseId={caseId} />;
  if (!Number.isInteger(n) || n <= 0) return <Navigate to={`/cases/${caseId}/read`} replace />;
  const find: Find = {
    found,
    open,
    host,
    toggle: () => {
      setFocusFind(!open);
      setOpen(!open);
    },
  };
  return (
    <>
      <OpenPage key={caseId} pageNo={n} find={find} />
      {open &&
        createPortal(
          <BundleSearch
            caseId={caseId}
            pageNo={n}
            result={found}
            onResult={(result) => {
              saveSearch(caseId, result);
              setFound(result);
            }}
            onOpen={(to) => to !== n && navigate(`/cases/${caseId}/read/${to}`)}
            onDone={() => setOpen(false)}
            focus={focusFind}
          />,
          host,
        )}
    </>
  );
}

/** `read` with no page: the reading order when focused review is on for the case, unless page order was asked for. */
function StartReading({ caseId }: { caseId: string }) {
  const state: unknown = useLocation().state;
  const pages = typeof state === "object" && state !== null && "order" in state && state.order === PAGE_ORDER.order;
  const choice = useFocusChoice(caseId);
  if (!pages && !choice.error) {
    if (!choice.data) return <Loading />;
    if (choice.data.on) return <Navigate to={orderLink(caseId)} replace />;
  }
  return <FirstUnread caseId={caseId} />;
}

/** In page order: open the first page not yet read (else page 1). */
function FirstUnread({ caseId }: { caseId: string }) {
  const first = useResource(
    () => unwrap(api.GET("/v1/cases/{case_id}/pages", { params: { path: { case_id: caseId }, query: { filter: "unread", limit: 1 } } })),
    [caseId],
  );
  if (first.error) return <LoadError onRetry={first.reload} />;
  if (!first.data) return <Loading />;
  return <Navigate to={`/cases/${caseId}/read/${first.data.pages[0]?.page_no ?? 1}`} replace />;
}


const typing = (t: EventTarget | null) => {
  const el = t as HTMLElement | null;
  return !!el && (["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName) || el.isContentEditable);
};

type PanelTab = "page" | "notes" | "clips";
type KeyPress = { key: string; shift: boolean };
/** Single keys that save something: off until the expert switches them on (U-054). */
const SAVING_KEYS = new Set(["t", "u", "r", "c", "1"]);
const PAGE_KEYS = new Set([...SAVING_KEYS, "j", "k", "n", "2", "3", "arrowright", "arrowleft"]);

/** What the page needs that is about the whole case, not the page: asked for once, and kept as the pages turn. */
interface CaseLists {
  queue: Resource<Schemas["UnreadableQueue"]>;
  clipList: ReturnType<typeof useClips>;
  states: ReturnType<typeof useReadingState>;
}

/** Holds the case's lists above the page, which starts afresh at every turn. Mount it with the case as its key. */
function OpenPage({ pageNo, find }: { pageNo: number; find: Find }) {
  const caseId = useCaseFrame().item.id;
  const queueAsked = useLastAsked();
  const queue = useResource(() => queueAsked.note(unwrap(api.GET("/v1/cases/{case_id}/pages/unreadable", casePath(caseId)))), [caseId]);
  useOnReturn(queue.reload); // another tab may have dealt with a page
  const clipList = useClips(caseId);
  const states = useReadingState(caseId); // page states and counts (ADR 0050); null while switched off
  useEffect(() => forgetClipImages, []); // the pictures kept for this case are let go on leaving it
  // A list whose last request failed is asked for again at the next page, even while an older answer is still shown.
  const retry = useRef(() => {});
  retry.current = () => {
    if (queueAsked.failed.current) queue.reload();
    if (clipList.failed.current) clipList.reload();
  };
  useEffect(() => retry.current(), [pageNo]);
  return <ReadPage key={pageNo} pageNo={pageNo} find={find} lists={{ queue, clipList, states }} />;
}

function ReadPage({ pageNo, find, lists: { queue, clipList, states } }: { pageNo: number; find: Find; lists: CaseLists }) {
  const { found } = find;
  const { item, pack } = useCaseFrame();
  const caseId = item.id;
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const factFromUrl = searchParams.get("fact");
  const opened = useRef(Date.now());
  // The version of the picture on the screen (what "I've read this page" names), and a count to fetch it again.
  const shownVersion = useRef<string | null>(null);
  const [pictureRound, setPictureRound] = useState(0);
  const here = useRef(true); // false once this page is left
  useEffect(() => {
    here.current = true;
    return () => {
      here.current = false;
    };
  }, []);
  const detail = useResource(() => unwrap(api.GET("/v1/cases/{case_id}/pages/{page_no}", { params: { path: { case_id: caseId, page_no: pageNo } } })), [caseId, pageNo], { cache: "reader/Reader#ReadPage:detail" });
  const progress = useResource(() => unwrap(api.GET("/v1/cases/{case_id}/progress", casePath(caseId))), [caseId], { cache: "reader/Reader#ReadPage:progress" });
  // The next page that exists (none after the last page), so Next and J stop there.
  const following = useResource(
    () => unwrap(api.GET("/v1/cases/{case_id}/pages", { params: { path: { case_id: caseId }, query: { cursor: pageNo, limit: 1 } } })).then((r) => r.pages[0]?.page_no ?? null),
    [caseId, pageNo],
  );
  // Flag `verify_at_cite`: findings are checked when they are cited, so the list counts nothing and opens nothing
  // by itself. Unreadable flags mean the last answer had, else off (the screen as it was).
  const lastCite = useRef(false);
  const flags = useResource(() => unwrap(api.GET("/v1/feature-flags")).then((r) => r.flags[VERIFY_AT_CITE] === true).catch(() => lastCite.current), [], { cache: "reader/Reader#ReadPage:flags" });
  const cite = flags.data === true;
  lastCite.current = cite;
  const [read, setRead] = useState(false);
  const [lastChecked, setLastChecked] = useState<string | null>(null);
  const receivedDay = detail.data?.received_day;
  const focused = useFocusOn(caseId); // the staff flag and the expert's choice for the case
  const focusChoice = useFocusChoice(caseId).data;
  // Clips (decision 0040): a box drawn over the page is cut and kept by the server. Not reading: it records no read.
  const [clipping, setClipping] = useState(false);
  const [clipBar, setClipBar] = useState<HTMLElement | null>(null);
  const openClip = searchParams.get("clip"); // opened from the tray: its box is outlined
  const entryId = focused ? searchParams.get("entry") : null; // opened from a group: "I've read this page" reads that entry
  const [readRound, setReadRound] = useState(0);
  const { opened: openedEntry, settled: entryLookedFor } = useOpenedEntry(caseId, entryId, read, readRound); // why it is here, once its page is read
  const readAgain = read && openedEntry?.entry.read_again === true; // the earlier read did not count: the server still asks for it
  const openedFrom: unknown = useLocation().state;
  // Opened from the reading order, going forward means on in that order (or back to the check it came from), for the button
  // and the keys alike. An entry that is gone once its page is read leaves an ordinary page.
  const check = entryId ? checkPart(openedFrom) : null;
  const inOrder = entryId !== null && (check !== null || openedEntry !== null || !entryLookedFor);
  const [orderNote, setOrderNote] = useState<{ say: WordKey; ordered: boolean } | null>(null);
  const matched = useMatchMarks(caseId, pageNo, read, openedEntry ? foundWords(openedEntry.entry) : [], openedEntry?.entry.matched ?? []);
  // From a group the server only accepts the read once it has sent this person the picture: wait for it (or its failure).
  const [pictureHere, setPictureHere] = useState(false);
  useEffect(() => {
    setPictureHere(false);
    if (!entryId) return;
    let live = true;
    const done = () => live && setPictureHere(true);
    pageImage(caseId, pageNo).then(done, done);
    return () => {
      live = false;
    };
  }, [caseId, pageNo, entryId]);
  const [facts, setFacts] = useState<Fact[] | null>(null);
  const [counts, setCounts] = useState<{ done: number; total: number; highlights: Schemas["Highlight"][] }>({ done: 0, total: 0, highlights: [] });
  const [reassigned, setReassigned] = useState(false);
  const [needsCheck, setNeedsCheck] = useState(false);
  const [focus, setFocus] = useState<string | null>(null);
  const [editing, setEditing] = useState<EditDraft | null>(null);
  const [pageWords, setPageWords] = useState<PageWord[] | null>(null);
  const [reasons, setReasons] = useState<Record<string, string>>({});
  const [askingWhy, setAskingWhy] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const workRef = useRef<HTMLDivElement>(null);
  const [splitPct, setSplitPct] = useState(loadSplitPct);
  const [info, setInfo] = useState<string | null>(null);
  // How the page is shown (held for the visit): fit, zoom and "Make it clearer" stay as the expert left them.
  const [startView] = useState(loadView);
  const { view, filter, zoomBy: zoomFrom, setFit, setClearer: setLook } = usePageView({ view: startView, onView: saveView });
  const [scale, setScale] = useState<number | null>(null);
  const scaleRef = useRef<number | null>(null);
  scaleRef.current = scale;
  const [clearer, setClearer] = useState(false);
  // How the page is turned for reading (display only; saved for the case, nothing is read again).
  const canTurn = (item.allowed_actions ?? []).includes("page.rotate");
  const [turn, setTurn] = useState(0);
  const [turnsBefore, setTurnsBefore] = useState<number[]>([]);
  const turnLoaded = useRef(false);
  const saving = useRef<Promise<unknown>>(Promise.resolve());
  const pages = useBundlePages(caseId);
  const [gotoText, setGotoText] = useState(String(pageNo));
  const [gotoError, setGotoError] = useState<string | null>(null);
  const [why, setWhy] = useState(false);
  const [timelineDraft, setTimelineDraft] = useState<{ id: string; value: string } | null>(null);
  const [sendingAgainst, setSendingAgainst] = useState<Fact | null>(null);
  const [saveKeys, setKeysOn] = useState(loadSaveKeys);
  const [tab, setTab] = useState<PanelTab>("page");
  /** Keys pressed while the page was still loading, done in order once it is here. */
  const pending = useRef<KeyPress[]>([]);
  // Finding words, two pages side by side and full screen: held for the visit, from page to page.
  const [tools, setTools] = useState<Tools>(loadTools);
  const [beside, setBeside] = useState<number | null>(null);
  const [besideText, setBesideText] = useState<string | null>(null);
  const [besideError, setBesideError] = useState<string | null>(null);
  const canChooseFocus = (item.allowed_actions ?? []).includes("question.confirm");
  const canNote = (item.allowed_actions ?? []).includes("page.read");
  // The toolbar's "More tools" panel and "Find words" (open again on the next page while a search is held).
  const [more, setMore] = useState(false);
  const [keys, setKeys] = useState(false);
  const [stripHidden, setStripHidden] = useState(loadStripHidden);
  const toggleStrip = useCallback(() => setStripHidden((h) => { saveStripHidden(!h); return !h; }), []);

  // The server answered that the suggestions are shut, so there is nothing more to wait for.
  const [shut, setShut] = useState(false);

  const loadFacts = useCallback(async () => {
    try {
      const { facts: list, reassigned: again, done, total, highlights, needs_check: flagged } = await unwrap(api.GET("/v1/cases/{case_id}/pages/{page_no}/facts", { params: { path: { case_id: caseId, page_no: String(pageNo) } } }));
      // The server answers only once the page was read, so the page counts as read from here.
      setRead(true);
      setShut(false);
      setFacts(list);
      setCounts({ done: done ?? 0, total: total ?? 0, highlights: highlights ?? [] });
      setReassigned(again ?? false);
      setNeedsCheck(flagged ?? false);
      setFocus((f) => {
        if (f) return f;
        if (factFromUrl && list.some((x) => x.id === factFromUrl)) return factFromUrl;
        return null; // the open row is worked out at render: the first suggestion, unless findings are checked when cited
      });
    } catch (error) {
      if (error instanceof ApiError && error.status === 423) { setShut(true); setFacts(null); setCounts({ done: 0, total: 0, highlights: [] }); setReassigned(false); setNeedsCheck(false); return "locked"; }
      else setNotice(errorMessage(error));
    }
  }, [caseId, pageNo, factFromUrl]);

  // Page states and the expert's record of them (ADR 0050); null and nothing drawn while switched off.
  const pageState = states.data?.pages?.find((x) => x.page_no === pageNo);
  const reviewing = usePageReview(caseId, pageNo, !!states.data && read, states.data?.complete === false, () => {
    void loadFacts();
    states.reload();
  });
  // The words behind "we weren't sure": asked for only when a suggestion has some (the page is then read).
  const unsureIds = (facts ?? []).flatMap((f) => (f.status !== "rejected" ? (f.unsure_word_ids ?? []) : []));
  const [wordsFailed, setWordsFailed] = useState(false);
  const wantWords = (unsureIds.length > 0 || reviewing.needsWords) && pageWords === null;
  useEffect(() => {
    if (!wantWords) return;
    let live = true;
    unwrap(api.GET("/v1/cases/{case_id}/pages/{page_no}/words", { params: { path: { case_id: caseId, page_no: String(pageNo) } } })).then(
      ({ words }) => live && setPageWords(words),
      () => live && setWordsFailed(true), // a card with unsure words still says to check them against the page
    );
    return () => {
      live = false;
    };
  }, [wantWords, caseId, pageNo]);

  const held = { words: pageWords, failed: wordsFailed };
  const canSettle = (item.allowed_actions ?? []).includes("fact.verify");
  // The system moved this page on while it was open: its suggestions may have too.
  const stateSeen = useRef(pageState?.state);
  useEffect(() => {
    if (stateSeen.current && pageState && stateSeen.current !== pageState.state && read) void loadFacts();
    stateSeen.current = pageState?.state;
  }, [pageState, read, loadFacts]);

  // The page says whether it was read; suggestions are asked for only when it was.
  useEffect(() => {
    if (!detail.data) return;
    if (!turnLoaded.current) {
      turnLoaded.current = true;
      setTurn(detail.data.turn ?? 0);
    }
    setRead(detail.data.read);
    // Read before, but its picture has changed since: the facts are locked again, so the page is to be read again.
    if (detail.data.read) void loadFacts().then((answer) => answer === "locked" && setRead(false));
  }, [detail.data, loadFacts]);

  // An error for the form the expert is filling in, shown under its Save button (not at the top of the panel).
  const [formError, setFormError] = useState<{ text: string; typeOut: boolean; tick?: boolean; action?: ErrorAction | null } | null>(null);
  // "Move to the clearer copy": the copy's words (once read) to choose from, and what stops the move.
  const [moving, setMoving] = useState<MoveDraft | null>(null);

  async function markRead() {
    if (busy || (read && !readAgain) || (entryId && !pictureHere)) return;
    setBusy(true);
    setNotice(null);
    try {
      const dwell_seconds = Math.max(0, Math.round((Date.now() - opened.current) / 1000));
      let changed = false;
      const readPage = async () => {
        // Pressed while the picture is still on its way: wait until it is on the screen (PageImage notes it first).
        if (!shownVersion.current) await pageImage(caseId, pageNo).catch(() => undefined);
        const source_version_id = here.current ? shownVersion.current : null; // a page left meanwhile is not read
        if (!source_version_id) throw new ApiError(409, "not_shown");
        const done = await unwrap(api.POST("/v1/cases/{case_id}/pages/{page_no}/read", { params: { path: { case_id: caseId, page_no: pageNo } }, body: { dwell_seconds, source_version_id } }));
        changed = done.page_changed;
      };
      if (entryId) {
        try {
          await unwrap(api.POST("/v1/cases/{case_id}/entries/{entry_id}/read", { params: { path: { case_id: caseId, entry_id: entryId } }, body: { dwell_seconds } }));
        } catch (error) {
          if (!(error instanceof ApiError && error.status === 404)) throw error;
          await readPage(); // the entry was replaced after the sorting (split): the page can still be read
        }
      } else {
        await readPage();
      }
      if (changed) {
        fetchPictureAgain();
        setNotice(w("read.page_changed"));
        return;
      }
      setRead(true);
      setReadRound((n) => n + 1);
      noteRead(caseId, pageNo);
      caseProgressChanged(caseId);
      await loadFacts();
      progress.reload();
    } catch (error) {
      if (!here.current) return;
      const unseen = error instanceof ApiError && (error.code === "not_shown" || error.code === "not_seen");
      if (unseen) fetchPictureAgain();
      setNotice(error instanceof ApiError && error.code === "not_shown" ? w("read.not_shown") : errorMessage(error));
    } finally {
      setBusy(false);
    }
  }

  /** Drops the kept picture, so the one now on the server is fetched, shown and noted as sent. */
  function fetchPictureAgain() {
    shownVersion.current = null;
    forgetPage(caseId, pageNo);
    setPictureRound((n) => n + 1);
  }

  /** Goes forward from an entry of the reading order: to the next one the server names, or back to the check. */
  async function goOnInOrder() {
    if (busy || !entryId) return;
    if (check !== null) return navigate(checkLink(caseId, check));
    setBusy(true);
    setNotice(null);
    setOrderNote(null);
    try {
      const next = await nextEntry(caseId, entryId);
      if ("to" in next) navigate(next.to);
      else setOrderNote(next);
    } catch (error) {
      setNotice(errorMessage(error));
    } finally {
      setBusy(false);
    }
  }

  // "Change a detail": the cited words start chosen, except on a "Please check" fact, whose words must be
  // chosen again (the server refuses its change without them). The page's words load once.
  async function startEdit(fact: Fact) {
    setFormError(null);
    setEditing({ id: fact.id, text: fact.value ?? "", words: mustChooseWords(fact) ? [] : fact.word_ids, fields: fieldDraft(fact, pack), eventDate: hasDate(fact) ? suggestTimelineDate(fact, pack, receivedDay) : null, misread: false });
    if (pageWords !== null) return;
    try {
      const { words } = await unwrap(api.GET("/v1/cases/{case_id}/pages/{page_no}/words", { params: { path: { case_id: caseId, page_no: String(pageNo) } } }));
      setPageWords(words);
    } catch (error) {
      setNotice(errorMessage(error));
    }
  }

  const hasDate = (f: Fact) => dateFieldKey(pack, f.kind) !== null;
  const eventDateChanged = (f: Fact) => !!editing?.eventDate && editing.eventDate !== (f.event_date ?? "").slice(0, 10);

  const toggleWord = (id: string) =>
    setEditing((e) => e && { ...e, words: e.words.includes(id) ? e.words.filter((x) => x !== id) : [...e.words, id] });

  function advanceFrom(list: Fact[], id: string) {
    if (cite) return setFocus(id); // no queue: the row stays where it is
    const after = list.slice(list.findIndex((f) => f.id === id) + 1).find((f) => f.status === "suggested");
    setFocus(after?.id ?? id);
  }

  async function act(
    fact: Fact,
    action: Action,
    extra: { new_value?: string; word_ids?: string[]; reason?: string; fields?: Record<string, unknown>; event_date?: string; corrected_words?: { word_ids: string[]; text: string } } = {},
  ) {
    if (busy) return;
    setBusy(true);
    setNotice(null);
    setFormError(null);
    try {
      const next = await unwrap(
        api.POST("/v1/cases/{case_id}/facts/{fact_id}/verify", {
          params: { path: { case_id: caseId, fact_id: fact.id } },
          headers: ifMatch(`"${fact.version}"`),
          body: { action, ...extra },
        }),
      );
      const list = (facts ?? []).map((f) => (f.id === next.id ? { ...next, related: f.related } : f));
      setFacts(list);
      setEditing(null);
      setTimelineDraft(null);
      setLastChecked(action === "correct" ? next.id : null);
      advanceFrom(list, next.id);
      caseProgressChanged(caseId);
      await loadFacts(); // the server recounts progress and highlights
    } catch (error) {
      if (error instanceof ApiError && error.status === 412) {
        setNotice(w("read.error.stale"));
        await loadFacts();
      } else {
        const inForm = editing?.id === fact.id || timelineDraft?.id === fact.id;
        const refused = error instanceof ApiError && error.status === 422;
        const notOnPage = refused && error.code !== "words_needed" && error.code !== "invalid_fields";
        const text = refused
          ? w(error.code === "words_needed" ? "read.error.words_needed" : error.code === "invalid_fields" ? "read.error.invalid_fields" : "read.error.not_in_page")
          : refusal(error);
        if (inForm) setFormError({ text, typeOut: notOnPage, tick: notOnPage && editing?.id === fact.id, action: errorAction(error, caseId) });
        else setNotice(text);
      }
    } finally {
      setBusy(false);
    }
  }

  const askWhy = (f: Fact) => setAskingWhy(f.id);
  const notRight = (f: Fact) => {
    setAskingWhy(null);
    return act(f, "not_right", reasons[f.id]?.trim() ? { reason: reasons[f.id]!.trim() } : {});
  };
  const orderedWords = (ids: string[]) => (pageWords ? inPageOrder(ids, pageWords) : ids);

  const saveEdit = (f: Fact) => {
    if (!editing || editing.id !== f.id) return;
    const headline = editing.text.trim();
    const valueChanged = headline !== (f.value ?? "").trim();
    const fieldsChanged = editableFields(f, pack).some((row) => (editing.fields[row.key] ?? "").trim() !== row.value.trim());
    const wordsChanged = orderedWords(editing.words).join() !== orderedWords(f.word_ids).join();
    const dayChanged = eventDateChanged(f);
    // Ticked: "The right words" is the expert's reading of the chosen words (decision 0018), so it is typed once.
    const misread = editing.misread && editing.words.length > 0 && headline ? headline : null;
    const stop = (key: "read.error.nothing_changed" | "read.error.words_needed" | "read.error.headline_needed") =>
      setFormError({ text: w(key), typeOut: false });
    if ((valueChanged || editing.misread) && !headline) return stop("read.error.headline_needed");
    if (!valueChanged && !misread && !fieldsChanged && !wordsChanged && !dayChanged) return stop("read.error.nothing_changed");
    if (editing.words.length === 0 && (valueChanged || mustChooseWords(f))) return stop("read.error.words_needed");
    setFormError(null);
    const body: { new_value?: string; word_ids?: string[]; fields?: Record<string, unknown>; event_date?: string; corrected_words?: { word_ids: string[]; text: string } } = {};
    if (misread) {
      // The expert's reading of the chosen words goes with the value it shows (the server checks the value against it).
      body.new_value = headline;
      body.word_ids = orderedWords(editing.words);
      body.corrected_words = { word_ids: body.word_ids, text: misread };
    } else if (valueChanged) {
      body.new_value = headline;
      body.word_ids = orderedWords(editing.words);
    } else if (wordsChanged) body.word_ids = orderedWords(editing.words);
    if (fieldsChanged || (dayChanged && hasDate(f))) body.fields = fieldsToSend(f, editing);
    if (dayChanged && editing.eventDate) body.event_date = editing.eventDate;
    void act(f, "edit", body);
  };

  // The server replaces the details and checks each against the pack's types, so send only the kind's own
  // fields, with numbers as numbers and dates as calendar days (never the date as written, which it refuses).
  function fieldsToSend(f: Fact, draft: EditDraft): Record<string, unknown> {
    const types = fieldTypes(pack, f.kind);
    if (Object.keys(types).length === 0) return { ...(f.fields ?? {}), ...draft.fields };
    const dayKey = dateFieldKey(pack, f.kind);
    const out: Record<string, unknown> = {};
    for (const [key, value] of Object.entries({ ...(f.fields ?? {}), ...draft.fields })) {
      const type = types[key];
      if (type === "date") {
        const day = key === dayKey && draft.eventDate ? draft.eventDate : typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value) ? value : null;
        if (day) out[key] = day;
      } else if ((type === "integer" || type === "number") && typeof value === "string") {
        out[key] = value.trim() === "" ? null : Number.isFinite(Number(value)) ? Number(value) : value;
      } else if (type) out[key] = value;
    }
    return out;
  }

  async function startMove(fact: Fact, to: number) {
    setEditing(null);
    setTimelineDraft(null);
    setFormError(null);
    setMoving({ id: fact.id, page: to, words: null, chosen: [], problem: null, readFirst: false });
    try {
      const { words } = await unwrap(api.GET("/v1/cases/{case_id}/pages/{page_no}/words", { params: { path: { case_id: caseId, page_no: String(to) } } }));
      setMoving((m) => !m || m.id !== fact.id ? m : { ...m, words });
    } catch (error) {
      const blind = error instanceof ApiError && error.status === 423;
      setMoving((m) => !m || m.id !== fact.id ? m : { ...m, readFirst: blind, problem: blind ? w("fact.move_read_first", { page: to }) : errorMessage(error) });
    }
  }

  async function saveMove(fact: Fact) {
    if (!moving || moving.id !== fact.id || busy) return;
    if (moving.chosen.length === 0) {
      setMoving({ ...moving, problem: w("fact.move_no_words") });
      return;
    }
    setBusy(true);
    setNotice(null);
    try {
      await unwrap(
        api.POST("/v1/cases/{case_id}/facts/{fact_id}/move", {
          params: { path: { case_id: caseId, fact_id: fact.id } },
          headers: ifMatch(`"${fact.version}"`),
          body: { to_page_no: moving.page, word_ids: moving.words ? inPageOrder(moving.chosen, moving.words) : moving.chosen },
        }),
      );
      const list = (facts ?? []).filter((f) => f.id !== fact.id);
      setFacts(list);
      setMoving(null);
      setInfo(w("read.moved", { page: moving.page }));
      setFocus(cite ? null : (list.find((f) => f.status === "suggested")?.id ?? list[0]?.id ?? null));
      await loadFacts();
    } catch (error) {
      if (error instanceof ApiError && error.status === 412) {
        setMoving(null);
        setNotice(w("read.error.stale"));
        await loadFacts();
      } else {
        const blind = error instanceof ApiError && error.status === 423;
        const refused = error instanceof ApiError && error.status === 422;
        const problem = blind ? w("fact.move_read_first", { page: moving.page }) : refused ? w("read.error.not_in_page") : errorMessage(error);
        setMoving((m) => m && { ...m, readFirst: blind, problem });
      }
    } finally {
      setBusy(false);
    }
  }

  const editCanSave = (f: Fact) => {
    if (!editing || editing.id !== f.id) return false;
    const valueChanged = editing.text.trim() !== (f.value ?? "").trim();
    return !(editing.words.length === 0 && (valueChanged || mustChooseWords(f)) && editing.text.trim() !== "");
  };

  async function undoCheck(fact: Fact) {
    if (busy) return;
    setBusy(true);
    setNotice(null);
    try {
      const path = "/v1/cases/{case_id}/facts/{fact_id}/undo";
      const next = await unwrap(
        api.POST(path, {
          params: { path: { case_id: caseId, fact_id: fact.id } },
          headers: ifMatch(`"${fact.version}"`),
        }),
      );
      setFacts((list) => (list ?? []).map((f) => (f.id === next.id ? { ...next, related: f.related } : f)));
      setFocus(next.id);
      setLastChecked(null);
      caseProgressChanged(caseId);
      await loadFacts();
    } catch (error) {
      if (error instanceof ApiError && error.status === 412) {
        setNotice(w("read.error.stale"));
        await loadFacts();
      } else {
        setNotice(refusal(error));
      }
    } finally {
      setBusy(false);
    }
  }

  async function checkSet(set: Fact[]) {
    if (busy) return;
    setBusy(true);
    setNotice(null);
    try {
      const path = "/v1/cases/{case_id}/pages/{page_no}/facts/check";
      const out = (await unwrap(
        api.POST(path, {
          params: { path: { case_id: caseId, page_no: pageNo } },
          body: { facts: set.map((f) => ({ id: f.id, version: f.version })) },
        }),
      ));
      const checked = new Map(out.facts.map((f) => [f.id, f]));
      setFacts((list) => (list ?? []).map((f) => (checked.has(f.id) ? { ...checked.get(f.id)!, related: f.related } : f)));
      caseProgressChanged(caseId);
      await loadFacts();
    } catch (error) {
      if (error instanceof ApiError && error.status === 412) {
        setNotice(w("read.error.stale"));
      } else {
        const refused = error instanceof ApiError && (error.status === 409 || error.status === 422);
        setNotice(refused ? w("read.error.check_set") : errorMessage(error));
      }
      await loadFacts();
    } finally {
      setBusy(false);
    }
  }

  const toggleFlag = (fact: Fact) => setFlag(fact, !fact.flagged);

  async function setFlag(fact: Fact, on: boolean) {
    if (busy) return;
    setBusy(true);
    setNotice(null);
    const call = on ? api.POST : api.DELETE;
    try {
      const out = await unwrap(call("/v1/cases/{case_id}/facts/{fact_id}/flag-point", { params: { path: { case_id: caseId, fact_id: fact.id } } }));
      setFacts((list) => (list ?? []).map((f) => (f.id === out.fact_id ? { ...f, flagged: out.flagged } : f)));
    } catch (error) {
      setNotice(errorMessage(error));
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => saveTools(tools), [tools]);

  /** Full screen: the browser's own where it has one, and the page view filling the window either way. */
  const setFull = useCallback((full: boolean) => {
    setTools((t) => ({ ...t, full }));
    try {
      if (full && !document.fullscreenElement) void document.documentElement.requestFullscreen?.()?.catch(() => undefined);
      if (!full && document.fullscreenElement) void document.exitFullscreen?.()?.catch(() => undefined);
    } catch {
      // The window-filling view still works without the browser's full screen.
    }
  }, []);
  useEffect(() => {
    const left = () => {
      if (!document.fullscreenElement) setTools((t) => (t.full ? { ...t, full: false } : t));
    };
    document.addEventListener("fullscreenchange", left);
    return () => document.removeEventListener("fullscreenchange", left);
  }, []);

  async function showBeside() {
    const n = Number((besideText ?? "").trim());
    if (!Number.isInteger(n) || n < 1) return setBesideError(w("read.goto_number"));
    // The loaded list may hold only part of the bundle: a page not in it is asked of the server.
    if (!pages?.some((p) => p.page_no === n)) {
      try {
        await unwrap(api.GET("/v1/cases/{case_id}/pages/{page_no}", { params: { path: { case_id: caseId, page_no: n } } }));
      } catch {
        return setBesideError(w("read.goto_none", { page: n }));
      }
    }
    setBesideError(null);
    setBesideText(null);
    setBeside(n);
  }

  /** Ctrl and the wheel, a pinch, or the zoom buttons: zoom from what is on screen now. */
  const zoomBy = (points: number) => zoomFrom(points, scaleRef.current ?? undefined);

  function showTurn(next: number, undoing: boolean) {
    if (!canTurn) return;
    if (!undoing) setTurnsBefore((list) => [...list, turn]);
    setTurn(next);
    // Saved in the order turned; a refusal is said, and the page stays as shown.
    saving.current = saving.current
      .then(() => unwrap(api.PUT("/v1/cases/{case_id}/pages/{page_no}/turn", { params: { path: { case_id: caseId, page_no: pageNo } }, body: { degrees: next as 0 | 90 | 180 | 270 } })))
      .catch((error: unknown) => setNotice(errorMessage(error)));
  }

  const saveClipHere = async (box: Rect, label: string) => {
    await saveClip(caseId, pageNo, box, label, turn);
    clipList.reload();
  };
  const openClipFrom = (clip: Clip) => navigate(`/cases/${caseId}/read/${clip.page_no}?clip=${clip.id}`);

  const turnPage = (by: number) => showTurn(turnBy(turn, by), false);
  function undoTurn() {
    const before = turnsBefore[turnsBefore.length - 1];
    if (before === undefined) return;
    setTurnsBefore((list) => list.slice(0, -1));
    showTurn(before, true);
  }

  /** A tool from More tools: do it, close the panel, and keep the keyboard on the More tools button. */
  const pick = (run: () => void) => () => run();
  /** The shortcuts have their own box: in More they sat below the fold of its sheet (N-021). */
  function openKeys() {
    setMore(false);
    setKeys(true);
  }
  function closeClearer() {
    setClearer(false);
    document.getElementById("rd-more-button")?.focus();
  }
  function closeMore() {
    setMore(false);
    document.getElementById("rd-more-button")?.focus();
  }


  // Opening the sliders from the menu puts the keyboard on them.
  useEffect(() => {
    if (clearer) document.querySelector<HTMLElement>("#rd-clearer input")?.focus();
  }, [clearer]);

  const openPage = (n: number) => n !== pageNo && navigate(`/cases/${caseId}/read/${n}`);
  async function goToPage() {
    const n = Number(gotoText.trim());
    if (!Number.isInteger(n) || n < 1) return setGotoError(w("read.goto_number"));
    if (pages) {
      if (!pages.some((p) => p.page_no === n)) return setGotoError(w("read.goto_none", { page: n }));
    } else {
      try {
        await unwrap(api.GET("/v1/cases/{case_id}/pages/{page_no}", { params: { path: { case_id: caseId, page_no: n } } }));
      } catch {
        return setGotoError(w("read.goto_none", { page: n }));
      }
    }
    setGotoError(null);
    openPage(n);
  }

  async function askClearerCopy() {
    if (busy) return;
    setBusy(true);
    setNotice(null);
    try {
      await unwrap(api.PATCH("/v1/cases/{case_id}/pages/{page_no}", { params: { path: { case_id: caseId, page_no: pageNo } }, body: { needs_clearer_copy: true } }));
      setInfo(w("read.clearer_asked"));
      queue.reload();
    } catch (error) {
      setNotice(errorMessage(error));
    } finally {
      setBusy(false);
    }
  }

  const nextPage = following.data ?? null;
  const go = (n: number) => n >= 1 && (n <= pageNo || n === nextPage) && navigate(`/cases/${caseId}/read/${n}`);
  const loading = !detail.error && (!detail.data || flags.data === undefined || (detail.data.read && facts === null && !shut));
  const forwardWaits = inOrder ? busy : following.data === undefined && !following.error;

  /** Do what a key asks; false when the key has nothing to do here. */
  function runKey({ key, shift }: KeyPress): boolean {
    // A letter that saves something waits for the switch, and never acts over a menu or a box being drawn.
    if (SAVING_KEYS.has(key) && (!saveKeys || more || clipping || document.querySelector('[role="menu"]'))) return false;
    // The facts' keys work only while the facts are in view.
    const target = tab === "page" ? openFact(facts, focus, cite) : null;
    if (key === "t" || key === "u") {
      // Not while words are chosen on the clearer copy: that view shows another page, and this one is hidden.
      if (moving) return false;
      if (key === "t") turnPage(shift ? -90 : 90);
      else undoTurn();
    }
    else if (key === "[") toggleStrip();
    else if (key === "f") setFull(!tools.full);
    else if (key === "escape" && tools.full) setFull(false);
    else if (key === "j" || key === "arrowright") {
      if (inOrder) void goOnInOrder();
      else go(nextPage ?? 0);
    }
    else if (key === "k" || key === "arrowleft") go(pageNo - 1);
    else if (key === "r") void markRead();
    else if ((key === "1" || key === "c") && target && allowed(target).correct) void act(target, "correct");
    else if ((key === "2" || key === "n") && target && allowed(target).notRight) askWhy(target);
    else if (key === "3" && target && allowed(target).edit) void startEdit(target);
    else return false;
    return true;
  }
  const latest = useRef({ runKey, loading, forwardWaits, more, closeMore, openKeys });
  latest.current = { runKey, loading, forwardWaits, more, closeMore, openKeys };

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey) return;
      const s = latest.current;
      // Escape closes More tools first, even from its sliders.
      if (e.key === "Escape" && s.more) {
        s.closeMore();
        e.preventDefault();
        return;
      }
      // A dialog has the keyboard to itself.
      if (typing(e.target) || document.querySelector('[role="dialog"], [role="alertdialog"], dialog[open]')) return;
      if (e.key === "?") {
        s.openKeys();
        e.preventDefault();
        return;
      }
      const press = { key: e.key.toLowerCase(), shift: e.shiftKey };
      const waits = s.loading || (s.forwardWaits && (press.key === "j" || press.key === "arrowright")) || pending.current.length > 0;
      if (waits && PAGE_KEYS.has(press.key)) pending.current.push(press);
      else if (!s.runKey(press)) return;
      e.preventDefault();
    }
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [pageNo]);

  useEffect(() => {
    if (loading || busy) return;
    while (pending.current.length > 0) {
      const next = pending.current[0]!;
      if (forwardWaits && (next.key === "j" || next.key === "arrowright")) return;
      pending.current.shift();
      if (runKey(next)) return;
    }
  });

  // A page-number message is about the last thing typed: the next thing done puts it away.
  useEffect(() => {
    if (!gotoError) return;
    const clear = () => setGotoError(null);
    document.addEventListener("click", clear);
    return () => document.removeEventListener("click", clear);
  }, [gotoError]);

  if (detail.error) {
    // No page to show because the case has none (N-047): that is not a failure to load.
    if (progress.data?.total === 0) return <NoPages caseId={caseId} />;
    if (!progress.data && !progress.error) return <Loading />;
    return <LoadError onRetry={detail.reload} />;
  }
  if (!detail.data || flags.data === undefined) return <Loading />;
  const page = detail.data;
  const left = progress.data ? Math.max(0, progress.data.total - progress.data.read) : 0;
  const hard = queue.data ? queue.data.total - queue.data.done : 0;
  const allRead = read && !!progress.data && progress.data.total > 0 && left === 0;
  const focusedFact = openFact(facts, focus, cite);
  const besideNo = beside ?? page.superseded_by_page_no ?? nextPage ?? (pageNo > 1 ? pageNo - 1 : null);

  const renderCard = (f: Fact) => (
    <Fragment key={f.id}>
    <FactCard
      fact={f}
      pack={pack}
      allFacts={facts ?? []}
      unsureWords={(f.unsure_word_ids ?? []).flatMap((id) => pageWords?.filter((x) => x.word_id === id).map((x) => x.text) ?? [])}
      focused={true}
      busy={busy}
      editing={editing?.id === f.id ? editing.text : null}
      editingFields={editing?.id === f.id ? editing.fields : null}
      canSave={editCanSave(f)}
      formError={formError?.text ?? null}
      tickHint={formError?.tick === true}
      formAction={formError?.action ?? null}
      clearerPage={page.superseded_by_page_no ?? null}
      moving={moving?.id === f.id ? { page: moving.page, pageHref: `/cases/${caseId}/read/${moving.page}`, problem: moving.problem, readFirst: moving.readFirst } : null}
      onStartMove={page.superseded_by_page_no ? () => void startMove(f, page.superseded_by_page_no!) : undefined}
      onSaveMove={() => void saveMove(f)}
      onCancelMove={() => setMoving(null)}
      misread={editing?.id === f.id && editing.words.length > 0 ? { ticked: editing.misread } : null}
      onMisread={(ticked) => setEditing((e) => e && { ...e, misread: ticked })}
      typeOutHref={formError?.typeOut ? `/cases/${caseId}/read/couldnt-read?page=${pageNo}` : undefined}
      typedWords={editing?.id === f.id && pageWords ? <TypedWordToggles words={pageWords} chosen={editing.words} onToggle={toggleWord} /> : undefined}
      reason={reasons[f.id] ?? ""}
      onFocus={() => setFocus(f.id)}
      onReason={(text) => setReasons((r) => ({ ...r, [f.id]: text }))}
      onCorrect={() => act(f, "correct")}
      askWhy={askingWhy === f.id}
      onAskWhy={() => askWhy(f)}
      onCancelWhy={() => { setReasons((r) => ({ ...r, [f.id]: "" })); setAskingWhy(null); }}
      onNotRight={() => notRight(f)}
      onStartEdit={() => { setMoving(null); void startEdit(f); }}
      onEditText={(text) => setEditing((e) => e && { ...e, text })}
      onEditField={(key, value) => setEditing((e) => e && { ...e, fields: { ...e.fields, [key]: value } })}
      editEventDate={editing?.id === f.id ? editing.eventDate : null}
      onEditEventDate={(value) => setEditing((e) => e && { ...e, eventDate: value })}
      onSaveEdit={() => saveEdit(f)}
      onCancelEdit={() => { setEditing(null); setFormError(null); }}
      onUndo={() => void undoCheck(f)}
      onFlag={() => (f.flagged ? void toggleFlag(f) : setSendingAgainst(f))}
      timelineDraft={timelineDraft?.id === f.id ? timelineDraft.value : null}
      onStartTimelineDate={() => {
        setEditing(null);
        setFormError(null);
        setTimelineDraft({ id: f.id, value: suggestTimelineDate(f, pack, receivedDay) });
      }}
      onTimelineDateChange={(value) => setTimelineDraft((d) => d && d.id === f.id ? { ...d, value } : d)}
      onSaveTimelineDate={() => {
        if (!timelineDraft || timelineDraft.id !== f.id || !timelineDraft.value) return;
        void act(f, "edit", { event_date: timelineDraft.value });
      }}
      onCancelTimelineDate={() => { setTimelineDraft(null); setFormError(null); }}
    />
    <FactChoices factId={f.id} kind={f.kind} pack={pack} state={reviewing} held={held} canSettle={canSettle} />
    </Fragment>
  );
  // Only while it is on this page and still checked: turning the page drops it with the page's facts.
  const checkedJustNow = tab === "page" ? facts?.find((f) => f.id === lastChecked && f.status === "verified") : undefined;
  const hardLink = (
    <>
      <Link className="rd-hard" to={`/cases/${caseId}/read/transcript`}>
        {w("transcript.by_transcript")}
      </Link>
      {focused && (
        <Link className="rd-hard" to={orderLink(caseId)}>
          {w("piles.link")}
        </Link>
      )}
      {hard > 0 && (
        <Link className="rd-hard rd-hard--warn" to={`/cases/${caseId}/read/couldnt-read`}>
          {w("read.couldnt_read", { count: hard })}
        </Link>
      )}
    </>
  );
  const sourceColour = (pack.source_types as Array<{ key: string; colour?: string }>).find((s) => s.key === page.source_type)?.colour;
  const readCount = progress.data ? count(progress.data.read, pack.locale) : "";

  // The View menu: the shared Menu (a real `role="menu"`), so no bar or page can clip or cover it.
  const viewMenu = (
    <Menu
      label={w("read.more_tools")}
      open={more}
      onOpenChange={(o) => {
        setMore(o);
      }}
      onCloseFocus={(e) => (clearer || keys) && e.preventDefault()}
      triggerId="rd-more-button"
      triggerClassName="av-button av-button--secondary rd-tool rd-view__more"
      noChevron
      trigger={
        <>
          <DotsIcon />
          {w("read.more_tools")}
          <ChevronIcon dir={more ? "up" : "down"} />
        </>
      }
    >
      {canTurn && (
        <MenuSection label={w("read.more.turning")}>
          <MenuRow icon={<TurnIcon />} onClick={pick(() => turnPage(90))}>{w("read.turn_page")}</MenuRow>
          <MenuRow icon={<TurnLeftIcon />} onClick={pick(() => turnPage(-90))}>{w("read.turn_left")}</MenuRow>
          <MenuRow icon={<UpsideDownIcon />} onClick={pick(() => turnPage(180))}>{w("read.upside_down")}</MenuRow>
          <MenuRow icon={<UndoIcon />} disabled={turnsBefore.length === 0} onClick={pick(undoTurn)}>{w("read.undo_turn")}</MenuRow>
        </MenuSection>
      )}
      <MenuSection label={w("read.more.size")}>
        <MenuRow icon={<FitWidthIcon />} pressed={view.fit === "width"} onClick={pick(() => setFit("width"))}>{w("read.fit_width")}</MenuRow>
        <MenuRow icon={<WholePageIcon />} pressed={view.fit === "page"} onClick={pick(() => setFit("page"))}>{w("read.whole_page")}</MenuRow>
      </MenuSection>
      <MenuSection label={w("read.more.view")}>
        <MenuRow icon={<TwoPagesIcon />} pressed={tools.twoPages} onClick={pick(() => setTools((t) => ({ ...t, twoPages: !t.twoPages })))}>{w("read.two_pages")}</MenuRow>
        <MenuRow icon={<ClearerCopyIcon />} disabled={busy} onClick={pick(() => void askClearerCopy())}>{w("read.clearer")}</MenuRow>
        <MenuRow icon={<SlidersIcon />} onClick={pick(() => setClearer(true))}>{w("read.clearer_view")}</MenuRow>
      </MenuSection>
      <MenuSection label={w("read.more.page")}>
        <MenuRow icon={<ClipIcon />} pressed={clipping} onClick={pick(() => setClipping((on) => !on))}>{w("clips.button")}</MenuRow>
        <MenuLink icon={<NotPatientIcon />} to={`/cases/${caseId}/bundle/not-this-patient?page=${pageNo}`}>{w("read.not_patient")}</MenuLink>
        {/* The button takes the keyboard back first, so closing the box returns it there. */}
        <MenuRow icon={<KeyboardIcon />} onClick={pick(() => { document.getElementById("rd-more-button")?.focus(); openKeys(); })}>{w("read.keys.heading")}</MenuRow>
      </MenuSection>
    </Menu>
  );

  const forward = w(check === null ? "read.keys.next_entry" : "read.keys.to_check");
  const shortcuts = keys && (
    <Dialog title={w("read.keys.heading")} onClose={() => setKeys(false)}>
      <Checkbox label={w("read.keys.switch")} checked={saveKeys} onChange={() => { setSaveKeys(!saveKeys); setKeysOn(!saveKeys); }} />
      <div className="rd-keys" role="group" aria-label={w("read.keys.heading")}>
        <p className="rd-hints">
          <span><kbd>C</kbd> {w("read.keys.correct")}</span>
          <span><kbd>N</kbd> {w("read.keys.not_right")}</span>
          <span><kbd>→</kbd> {inOrder ? forward : w("read.keys.next")}</span>
        </p>
        <p>{inOrder ? w("read.keys.more_entry", { forward }) : w("read.keys.more")}</p>
      </div>
      <Button variant="secondary" onClick={() => setKeys(false)}>{w("read.done")}</Button>
    </Dialog>
  );

  return (
    <div className={tools.full ? "rd rd--full" : "rd"}>
      {shortcuts}
      {page.in_period && (
        <div className="rd-banner">
          <div className="rd-banner__row">
            <svg className="rd-banner__eye" width="24" height="24" viewBox="0 0 24 24" aria-hidden="true" focusable="false" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z" />
              <circle cx="12" cy="12" r="3" />
            </svg>
            <p>
              <strong>{w("read.in_period")}</strong>{page.period_start && page.period_end ? ` ${periodRange(page.period_start, page.period_end, pack.locale)} ` : " "}{read ? w("read.in_period_after") : ""}
            </p>
            <button type="button" className="av-text-link rd-why" aria-expanded={why} onClick={() => setWhy((v) => !v)}>
              {w("read.why")}
            </button>
          </div>
          {why && <p className="rd-why-text">{w("read.why_text")}</p>}
        </div>
      )}

      {/* One quiet row across the whole width: where the page comes from, the page capsule, then the tools. */}
      <div className="rd-bar" role="toolbar" aria-label={w("read.view_bar")}>
        <p className="rd-source">
          {sourceColour && <span className="rd-source__dot" style={{ background: sourceColour }} aria-hidden="true" />}
          <strong>{sourceLabel(pack, page.source_type)}</strong>
        </p>
        <form
          className="rd-cap rd-goto"
          onSubmit={(e) => {
            e.preventDefault();
            void goToPage();
          }}
        >
          <Button variant="secondary" className="rd-tool rd-goto__step" aria-label={w("read.page_before")} disabled={pageNo <= 1} onClick={() => go(pageNo - 1)}>
            <ChevronIcon dir="left" />
          </Button>
          <label className="rd-goto__label">
            <span aria-hidden="true">{w("read.page_word")}</span>
            <input
              id="rd-goto"
              className="rd-goto__input"
              type="text"
              inputMode="numeric"
              autoComplete="off"
              aria-label={w("read.goto")}
              value={gotoText}
              aria-describedby={gotoError ? "rd-goto-error" : undefined}
              onFocus={(e) => e.target.select()}
              onChange={(e) => {
                setGotoText(e.target.value);
                setGotoError(null);
              }}
            />
            {progress.data && <span>{w("read.page_of", { total: count(progress.data.total, pack.locale) })}</span>}
          </label>
          <Button variant="secondary" className="rd-tool rd-goto__step" aria-label={w("read.page_after")} disabled={nextPage === null} onClick={() => nextPage !== null && go(nextPage)}>
            <ChevronIcon dir="right" />
          </Button>
        </form>
        <div className="rd-view">
          <span className="rd-cap rd-view__group">
            <Button variant="secondary" className="rd-tool" aria-label={w("read.zoom_out")} disabled={view.fit === "zoom" && view.zoom <= ZOOM_MIN} onClick={() => zoomBy(-ZOOM_STEP)}>
              −
            </Button>
            <span className="rd-ref rd-view__level" aria-live="polite">
              {w("read.zoom_level", { percent: view.fit === "zoom" ? view.zoom : (scale ?? 100) })}
            </span>
            <Button variant="secondary" className="rd-tool" aria-label={w("read.zoom_in")} disabled={view.fit === "zoom" && view.zoom >= ZOOM_MAX} onClick={() => zoomBy(ZOOM_STEP)}>
              +
            </Button>
          </span>
          <Button variant="secondary" className="rd-tool" aria-expanded={find.open} aria-controls="rd-find" onClick={find.toggle}>
            <FindIcon />
            <span className="rd-tool__label">{w("read.find")}</span>
          </Button>
          {filter && (
            <Button variant="secondary" className="rd-tool rd-view__chip" aria-expanded={clearer} aria-controls="rd-clearer" onClick={() => setClearer(true)}>
              <SlidersIcon />
              {w("read.clearer_on")}
            </Button>
          )}
          {viewMenu}
          <Button variant="secondary" className="rd-tool rd-view__full" aria-pressed={tools.full} aria-label={w(tools.full ? "read.leave_full_screen" : "read.full_screen")} onClick={() => setFull(!tools.full)}>
            <FullScreenIcon leave={tools.full} />
          </Button>
        </div>
      </div>
      {gotoError && (
        <p id="rd-goto-error" className="rd-goto__error" role="alert">
          {gotoError}
        </p>
      )}
      {clipping && <div ref={setClipBar} />}
      {find.open && (
        <div
          id="rd-find"
          className="rd-find-slot"
          ref={(el) => {
            if (el && !el.contains(find.host)) el.appendChild(find.host);
          }}
        />
      )}

      <div className="rd-work" ref={workRef} style={{ "--rd-split": `${splitPct}%` } as CSSProperties}>
        <section className="rd-pane" aria-label={w("read.page_alt", { page: pageNo })}>
          {tools.twoPages && besideNo !== null && (
            <form
              className="rd-goto rd-beside"
              onSubmit={(e) => {
                e.preventDefault();
                void showBeside();
              }}
            >
              <label htmlFor="rd-beside" className="rd-label">
                {w("read.beside")}
              </label>
              <input
                id="rd-beside"
                className="av-input rd-goto__input"
                type="text"
                inputMode="numeric"
                autoComplete="off"
                value={besideText ?? String(besideNo)}
                aria-describedby={besideError ? "rd-beside-error" : undefined}
                onChange={(e) => {
                  setBesideText(e.target.value);
                  setBesideError(null);
                }}
              />
              <Button type="submit" variant="secondary">
                {w("read.beside_show")}
              </Button>
              {besideError && (
                <p id="rd-beside-error" className="rd-goto__error" role="alert">
                  {besideError}
                </p>
              )}
            </form>
          )}
          <div className={tools.twoPages ? "rd-viewer rd-viewer--two" : "rd-viewer"}>
            {clearer && (
              <div id="rd-clearer" className="rd-clearer rd-clearer--float" role="group" aria-label={w("read.clearer_panel")} onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); closeClearer(); } }}>
                {(["brightness", "contrast"] as const).map((k) => (
                  <label key={k} className="rd-clearer__row">
                    <span className="rd-label">{w(k === "brightness" ? "read.brightness" : "read.contrast")}</span>
                    <input type="range" min={50} max={200} step={5} value={view[k]} onChange={(e) => setLook({ [k]: Number(e.target.value) })} />
                  </label>
                ))}
                <div className="rd-clearer__buttons">
                  <Button variant="secondary" onClick={() => setLook({ brightness: 100, contrast: 100 })}>
                    {w("read.back_to_normal")}
                  </Button>
                  <Button variant="secondary" onClick={closeClearer}>{w("read.done")}</Button>
                </div>
              </div>
            )}
            {pages && !stripHidden && (
              <div className="rd-strip-col">
                <Button variant="secondary" className="rd-strip-col__toggle" onClick={toggleStrip}>
                  <SidebarIcon /> {w("read.strip_hide")}
                </Button>
                <PageStrip caseId={caseId} pages={pages} current={pageNo} currentRead={read} onOpen={openPage} notes={states.data ? new Map((states.data.pages ?? []).map((x) => [x.page_no, stateWords(x)])) : undefined} />
              </div>
            )}
            {pages && stripHidden && (
              <Button variant="secondary" className="rd-strip-show" onClick={toggleStrip}>
                <SidebarIcon /> {w("read.strip_show")}
              </Button>
            )}
            {moving?.words ? (
              <PageImage key={`move-${moving.page}`} caseId={caseId} pageNo={moving.page} view={view} filter={filter} onZoom={zoomBy} onScale={setScale}>
                <WordToggles
                  words={moving.words}
                  chosen={moving.chosen}
                  onToggle={(id) => setMoving((m) => m && { ...m, problem: null, chosen: m.chosen.includes(id) ? m.chosen.filter((x) => x !== id) : [...m.chosen, id] })}
                />
              </PageImage>
            ) : (
              <PageImage
                caseId={caseId}
                pageNo={pageNo}
                reload={pictureRound}
                onShown={(version) => (shownVersion.current = version)}
                turn={turn}
                view={view}
                filter={filter}
                onZoom={zoomBy}
                onScale={setScale}
                panning={!clipping}
                overlay={
                  <>
                    <ClipMarks clips={clipList.clips} pageNo={pageNo} turn={turn} open={openClip} />
                    {clipping && <ClipDraw key={pageNo} onSave={saveClipHere} onDone={() => setClipping(false)} barHost={clipBar} />}
                  </>
                }
              >
                <Highlights highlights={counts.highlights} focus={focusedFact?.id ?? null} />
                <UnsureMarks words={(pageWords ?? []).filter((x) => unsureIds.includes(x.word_id))} />
                <SearchMarks result={found} pageNo={pageNo} />
                <MatchMarks boxes={matched.boxes} />
                {editing && pageWords && <WordToggles words={pageWords} chosen={editing.words} onToggle={toggleWord} />}
              </PageImage>
            )}
            {tools.twoPages && besideNo !== null && !moving?.words && (
              <PageImage key={`beside-${besideNo}`} caseId={caseId} pageNo={besideNo} turn={0} view={view} filter={filter} onZoom={zoomBy} onScale={() => undefined}>
                <SearchMarks result={found} pageNo={besideNo} />
              </PageImage>
            )}
          </div>
        </section>

        <SplitDivider areaRef={workRef} value={splitPct} min={MIN_SPLIT_PCT} max={MAX_SPLIT_PCT} label={w("read.resize_split")} className="rd-split" onChange={setSplitPct} onCommit={saveSplitPct} />

        <aside className="rd-side" aria-label={w("read.found")}>
          {notice && <Notice tone="error">{notice}</Notice>}
          {orderNote && !notice && (
            <Notice>
              {w(orderNote.say)}{" "}
              {!orderNote.ordered && <Link to={`/cases/${caseId}/read`} state={PAGE_ORDER}>{w("piles.page_order")}</Link>}
            </Notice>
          )}
          {info && !notice && <Notice tone="success">{info}</Notice>}
          {/* The queue has moved on, so the check just made can be taken back from here. */}
          {checkedJustNow && (
            <div className="rd-done" role="status">
              <p>{w("fact.marked_correct")}</p>
              <Button variant="quiet" disabled={busy} onClick={() => void undoCheck(checkedJustNow)}>
                {w("fact.undo_last")}
              </Button>
            </div>
          )}
          {readAgain && <Notice tone="amber">{w("piles.read_again_why")}</Notice>}
          {matched.boxes.length > 0 && <Notice tone="info">{matched.term ? w("piles.marked", { term: matched.term }) : w("piles.marked_plain")}</Notice>}
          {read && openedEntry && ((openedEntry.entry.raises?.length ?? 0) > 0 || (openedEntry.entry.obligations?.length ?? 0) > 0) && (
            <section className="rd-opened-why">
              <h2>{w("piles.why")}</h2>
              <Why entry={openedEntry.entry} />
            </section>
          )}
          {reassigned && facts !== null && <Notice tone="info">{w("read.reassigned")}</Notice>}
          {tab === "page" && <PageStatus page={pageState} />}
          <div className="rd-tabs">
            <SegmentedControl label={w("read.panel")} value={tab} onChange={(v) => setTab(v as PanelTab)} options={(["page", "notes", "clips"] as const).map((value) => ({ value, label: w(`read.panel.${value}`) }))} />
          </div>
          {tab === "page" && focusChoice?.available && !focusChoice.on && progress.data?.read === 0 && canChooseFocus && (
            <Notice>
              <p>{w("read.can_focus")}</p>
              <LinkButton variant="secondary" to={screenPath("questions", { caseId }) ?? `/cases/${caseId}`}>{w("read.can_focus_link")}</LinkButton>
            </Notice>
          )}
          {tab === "page" && allRead && (
            <div className="rd-done">
              <p>{w("read.all_read", { total: count(progress.data!.total, pack.locale) })}</p>
              <LinkButton variant="secondary" to={`/cases/${caseId}/timeline`}>{w("read.see_timeline")}</LinkButton>
            </div>
          )}
          {tab !== "page" ? null : facts === null ? (
            <div className="rd-blind">
              <EyeIcon />
              <h2>{w("read.read_first")}</h2>
              <p>{w("read.not_read_yet")}</p>
              <p className="av-visually-hidden">{w("read.not_read_why")}</p>
            </div>
          ) : (
            <>
              <div className="rd-side__head">
                <h2>{w("read.found")}</h2>
                <PageRef page={pageNo} />
              </div>
              {facts?.length === 0 && <p className="rd-note">{w(needsCheck ? "read.needs_check" : page.source_type ? "read.none_found" : "read.still_reading")}</p>}
              {facts && facts.length > 0 && needsCheck && <Notice tone="info">{w("read.may_have_missed")}</Notice>}
              {facts && facts.length > 0 && (
                <FactList pack={pack} facts={facts} done={counts.done} total={counts.total} checkWhenCited={cite} focus={focusedFact?.id ?? null} onFocus={setFocus} onCheckSet={(set) => void checkSet(set)} busy={busy}>
                  {renderCard}
                </FactList>
              )}
              <PagePanel state={reviewing} held={held} canSettle={canSettle} />
            </>
          )}
          {tab === "clips" && <ClipsTray caseId={caseId} clips={clipList.clips} reload={clipList.reload} onOpen={openClipFrom} loading={clipList.loading} failed={!!clipList.error} />}
          {canNote ? <MyNotes caseId={caseId} pageNo={pageNo} trailing={hardLink} tab={tab} /> : tab === "page" && <div className="rd-notes"><div className="rd-notes__line">{hardLink}</div></div>}
        </aside>
      </div>

      <footer className="rd-foot">
        <Button variant="secondary" className="rd-foot__prev" arrow="back" disabled={pageNo <= 1} onClick={() => go(pageNo - 1)}>
          {w("read.previous")}
        </Button>
        <div className="rd-progress">
          {states.data && <Counts state={states.data} locale={pack.locale} />}
          {progress.data && (
            <>
              <p>
                <strong>{w(states.data ? "state.read_count" : "read.read_count", { read: readCount, total: count(progress.data.total, pack.locale) })}</strong>
                {left > 0 && <span className="rd-progress__left"> {w("read.to_go", { left: count(left, pack.locale) })}</span>}
              </p>
              <ProgressBar max={progress.data.total || 1} value={progress.data.read} label={[w("read.progress_done", { read: progress.data.read, total: progress.data.total }), left === 0 ? w("read.progress_every") : ""].join(" ").trim()} />
            </>
          )}
        </div>
        {read && !readAgain && inOrder ? (
          <Button arrow={check === null} disabled={busy || (check === null && !openedEntry)} onClick={() => void goOnInOrder()}>
            {w(check === null ? "piles.next_entry" : "piles.spot_back")}
          </Button>
        ) : read && !readAgain ? (
          <Button arrow disabled={nextPage === null} onClick={() => nextPage !== null && go(nextPage)}>
            {w("read.next")}
          </Button>
        ) : (
          <Button disabled={busy || (entryId !== null && !pictureHere)} onClick={() => void markRead()}>
            <TickIcon />
            {w("read.mark_read")}
          </Button>
        )}
      </footer>
      {sendingAgainst && (
        <AgainstDialog
          caseId={caseId}
          factId={sendingAgainst.id}
          sides={pack.point_sides}
          onClose={() => setSendingAgainst(null)}
          onAdded={(already) => {
            const fact = sendingAgainst;
            setSendingAgainst(null);
            void setFlag(fact, true).then(() => already && setNotice(w("against.already")));
          }}
        />
      )}
    </div>
  );
}
