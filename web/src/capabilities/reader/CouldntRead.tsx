// Screen 10, Pages we couldn't read. The expert types out each page the machine could not read, says
// whether it matters, and moves on. The server stores the typing and decides what follows.
import { useEffect, useId, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useCaseFrame } from "../../foundation/lib/caseFrame";
import { errorMessage } from "../../foundation/lib/errors";
import { useUpload } from "../../foundation/lib/useUpload";
import { api, unwrap, type Schemas } from "../../foundation/platform-client";
import { BackLink, Button, ChoicePills, DictationBar, LoadError, Loading, Notice, ProgressBar, TextLink } from "../../foundation/ui";
import { casePath, count, sourceLabel } from "./data";
import { PageImage } from "./PageImage";
import { SecondReading } from "./SecondReading";
import { forgetPage } from "../../foundation/lib/pageImageCache";
import { uploadLaterRecords } from "./upload";
import { w } from "./words";

type Queue = Schemas["UnreadableQueue"];
type Relevance = "relevant" | "background";
type NoFacts = Schemas["NoFacts"];

/** One link to each page, to open it in the reader. */
function PageList({ caseId, pages, title }: { caseId: string; pages: number[]; title?: string }) {
  if (pages.length === 0) return null;
  return (
    <>
      {title && <p>{title}</p>}
      <ul className="rd-page-links">
        {pages.map((n) => (
          <li key={n}>
            <TextLink to={`/cases/${caseId}/read/${n}`}>{w("unreadable.page_link", { page: n })}</TextLink>
          </li>
        ))}
      </ul>
    </>
  );
}

export function CouldntRead() {
  const { item, pack } = useCaseFrame();
  const caseId = item.id;
  const [queue, setQueue] = useState<Queue | null>(null);
  const [failed, setFailed] = useState(false);
  const [selected, setSelected] = useState<number | null>(null);
  const [text, setText] = useState("");
  // The page's current reading, as loaded into the box (only once the page is read: the words endpoint is behind rule 3).
  const [prefill, setPrefill] = useState("");
  const [why, setWhy] = useState<string | null>(null);
  const chosen = useRef<number | null>(null);
  const whyId = useId();
  const [relevance, setRelevance] = useState<Relevance | null>(null);
  const [busy, setBusy] = useState(false);
  const upload = useUpload();
  const [copying, setCopying] = useState(false);
  const [copyOf, setCopyOf] = useState("");
  const fileId = useId();
  const hardId = useId();
  // The pipeline's list of pages that gave no facts: undefined while it loads, null if it could not be loaded.
  const [noFacts, setNoFacts] = useState<NoFacts | null | undefined>(undefined);
  const [params] = useSearchParams();
  const wanted = Number(params.get("page")) || null;
  const [notice, setNotice] = useState<{ tone: "error" | "success"; text: string } | null>(null);

  const fetchQueue = () => unwrap(api.GET("/v1/cases/{case_id}/pages/unreadable", casePath(caseId)));

  function choose(page: Schemas["UnreadablePage"] | undefined) {
    setSelected(page?.page_no ?? null);
    setText("");
    setPrefill("");
    setWhy(null);
    chosen.current = page?.page_no ?? null;
    if (page) void startFrom(page.page_no);
    setRelevance((page?.relevance as Relevance | null) ?? null);
    setNotice(null);
    setCopying(false);
    setCopyOf("");
  }

  // Starts the type-out from the page's current reading, with the expert's corrections in place.
  async function startFrom(pageNo: number) {
    try {
      const { reading } = await unwrap(api.GET("/v1/cases/{case_id}/pages/{page_no}/words", { params: { path: { case_id: caseId, page_no: String(pageNo) } } }));
      if (chosen.current !== pageNo || !reading?.trim()) return;
      setPrefill(reading);
      setText((t) => (t === "" ? reading : t));
    } catch {
      /* not read yet, or no words: start empty */
    }
  }

  useEffect(() => {
    let live = true;
    unwrap(api.GET("/v1/cases/{case_id}/bundle/summary", casePath(caseId))).then(
      (s) => live && setNoFacts(s.no_facts ?? null),
      () => live && setNoFacts(null),
    );
    return () => {
      live = false;
    };
  }, [caseId]);

  useEffect(() => {
    let live = true;
    fetchQueue().then(
      async (q) => {
        if (!live) return;
        // Asked for one page (a badly read page still has words, so it isn't in the list): add it to the front.
        if (wanted !== null && !q.pages.some((p) => p.page_no === wanted)) {
          try {
            const d = await unwrap(api.GET("/v1/cases/{case_id}/pages/{page_no}", { params: { path: { case_id: caseId, page_no: wanted } } }));
            q = {
              ...q,
              total: q.total + 1,
              pages: [{ page_no: d.page_no, page_id: d.page_id, source_type: d.source_type, handwriting: d.handwriting, relevance: d.relevance, has_transcription: d.has_transcription, needs_clearer_copy: d.needs_clearer_copy, is_copy: false, has_clearer_copy: false, done: false }, ...q.pages],
            };
          } catch {
            /* fall back to the list as it is */
          }
        }
        if (!live) return;
        setQueue(q);
        choose(q.pages.find((p) => p.page_no === wanted) ?? q.pages.find((p) => !p.done));
      },
      () => live && setFailed(true),
    );
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [caseId]);

  if (failed) return <LoadError onRetry={() => window.location.reload()} />;
  if (!queue) return <Loading />;
  const current = queue.pages.find((p) => p.page_no === selected);
  // A page waiting to be typed out is not listed again.
  const waiting = new Set(queue.pages.map((p) => p.page_no));
  const others = (list: number[] | undefined) => (list ?? []).filter((n) => !waiting.has(n));
  const hardPages = others(queue.hard_pages);
  const failedPages = others(noFacts?.failed_pages);
  const emptyPages = others(noFacts?.empty_pages);
  const anyNoFacts = failedPages.length + emptyPages.length > 0;
  const nothing = noFacts && !anyNoFacts && hardPages.length === 0;

  async function saveAndNext() {
    if (!current || busy) return;
    if (!text.trim()) return setWhy(w("unreadable.reason.type_first"));
    if (prefill.trim() && text.trim() === prefill.trim()) return setWhy(w("unreadable.reason.nothing_changed"));
    setWhy(null);
    setBusy(true);
    setNotice(null);
    try {
      await unwrap(
        api.PUT("/v1/cases/{case_id}/pages/{page_no}/transcription", {
          params: { path: { case_id: caseId, page_no: current.page_no } },
          body: { text: text.trim(), ...(relevance ? { relevance } : {}) },
        }),
      );
      const fresh = await fetchQueue();
      setQueue(fresh);
      const at = fresh.pages.findIndex((p) => p.page_no === current.page_no);
      choose(fresh.pages.slice(at + 1).find((p) => !p.done) ?? fresh.pages.find((p) => !p.done));
    } catch (error) {
      setNotice({ tone: "error", text: errorMessage(error, { unavailable: "reader.unreadable.error.unavailable" }) });
    } finally {
      setBusy(false);
    }
  }

  // Runs one action on this page, then moves to the next page still to do.
  async function settle(run: () => Promise<void>, failure: string, success?: string) {
    if (!current || busy) return;
    setBusy(true);
    setNotice(null);
    try {
      await run();
      const fresh = await fetchQueue();
      setQueue(fresh);
      const at = fresh.pages.findIndex((p) => p.page_no === current.page_no);
      choose(fresh.pages.slice(at + 1).find((p) => !p.done) ?? fresh.pages.find((p) => !p.done));
      if (success) setNotice({ tone: "success", text: success });
    } catch (error) {
      setNotice({ tone: "error", text: failure || errorMessage(error) });
    } finally {
      setBusy(false);
    }
  }

  const askForClearerCopy = () =>
    settle(
      async () => {
        await unwrap(
          api.PATCH("/v1/cases/{case_id}/pages/{page_no}", {
            params: { path: { case_id: caseId, page_no: current!.page_no } },
            body: { needs_clearer_copy: true },
          }),
        );
      },
      w("unreadable.error.generic"),
      w("unreadable.clearer_asked"),
    );

  const nothingRelevant = () =>
    settle(async () => {
      await unwrap(api.PATCH("/v1/cases/{case_id}/pages/{page_no}", { params: { path: { case_id: caseId, page_no: current!.page_no } }, body: { relevance: "nothing" } }));
    }, "");

  const setAsideAsCopy = () =>
    settle(async () => {
      await unwrap(
        api.PUT("/v1/cases/{case_id}/pages/{page_id}/duplicate", {
          params: { path: { case_id: caseId, page_id: current!.page_id } },
          body: { copy_of_page_no: Number(copyOf) },
        }),
      );
    }, w("unreadable.copy_error"));

  const addClearerCopy = (file: File) =>
    settle(async () => {
      const document_id = await uploadLaterRecords(caseId, file, upload.options());
      await unwrap(api.POST("/v1/cases/{case_id}/documents/append", { params: { path: { case_id: caseId } }, body: { document_ids: [document_id] } }));
      await unwrap(api.POST("/v1/cases/{case_id}/pages/{page_id}/replace", { params: { path: { case_id: caseId, page_id: current!.page_id } }, body: { document_id } }));
      forgetPage(caseId, current!.page_no);
    }, w("unreadable.add_error"));

  return (
    <div className="rd rd--narrow">
      <BackLink to={`/cases/${caseId}/read`}>{w("unreadable.back")}</BackLink>
      {queue.total === 0 ? (
        <h1>{w("unreadable.title")}</h1>
      ) : (
        <div className="rd-head">
          <div>
            <h1>{w("unreadable.title")}</h1>
            <p className="rd-lead">{w("unreadable.lead")}</p>
          </div>
          <div className="rd-progress">
            <p>
              <strong>{w("unreadable.done", { done: count(queue.done, pack.locale), total: count(queue.total, pack.locale) })}</strong>
            </p>
            <ProgressBar max={queue.total || 1} value={queue.done} label={w("unreadable.done", { done: count(queue.done, pack.locale), total: count(queue.total, pack.locale) })} />
          </div>
        </div>
      )}

      {!current ? (
        (queue.total > 0 || nothing) && (
          <Notice tone="success">
            <p>{w(queue.total === 0 ? "unreadable.none" : "unreadable.all_done")}</p>
          </Notice>
        )
      ) : (
        <div className="rd-work">
          <section className="rd-pane" aria-label={w("read.page_alt", { page: current.page_no })}>
            <p className="rd-source">
              {current.handwriting && <span className="rd-tag">{w("unreadable.handwriting")}</span>}{" "}
              {sourceLabel(pack, current.source_type)} <span className="rd-ref">{w("read.page_ref", { page: current.page_no })}</span>
            </p>
            <PageImage caseId={caseId} pageNo={current.page_no} />
          </section>

          <section className="rd-side">
            <div className="av-card rd-form">
              <DictationBar caseId={caseId} context="page_transcription" label={w("unreadable.text_label")} value={text} onChange={setText} />
              {why && (
                <p id={whyId} role="alert" className="rd-form-error__text">
                  {why}
                </p>
              )}
              <ChoicePills
                label={w("unreadable.relevance")}
                name="relevance"
                value={relevance}
                onChange={(v) => setRelevance(v as Relevance)}
                options={(["relevant", "background"] as const).map((r) => ({ value: r, label: w(`unreadable.${r}`) }))}
              />
            </div>
            <SecondReading caseId={caseId} pageNo={current.page_no} />
            {notice && <Notice tone={notice.tone}>{notice.text}</Notice>}
            {current.needs_clearer_copy && !notice && <p className="rd-note">{w("unreadable.clearer_asked")}</p>}
            <p className="rd-label rd-label--small">{w("unreadable.choose")}</p>
            <div className="rd-choices">
              <Button variant="secondary" disabled={busy} onClick={() => void nothingRelevant()}>
                {w("unreadable.nothing")}
              </Button>
              <Button variant="secondary" disabled={busy} aria-expanded={copying} onClick={() => setCopying((v) => !v)}>
                {w("unreadable.is_copy")}
              </Button>
              <Button variant="secondary" disabled={busy || current.needs_clearer_copy} onClick={() => void askForClearerCopy()}>
                {w("unreadable.clearer")}
              </Button>
              <label htmlFor={fileId} className="av-button av-button--secondary">
                {w("unreadable.add_clearer")}
              </label>
              <input
                id={fileId}
                type="file"
                accept="application/pdf,image/*"
                className="av-visually-hidden"
                disabled={busy}
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  e.target.value = "";
                  if (file) void addClearerCopy(file);
                }}
              />
              {upload.status && <p role="status" className="av-muted">{upload.status}</p>}
            </div>
            {copying && (
              <div className="rd-copy">
                <label className="rd-label" htmlFor={`${fileId}-n`}>
                  {w("unreadable.copy_of")}
                </label>
                <input id={`${fileId}-n`} className="av-input" inputMode="numeric" value={copyOf} onChange={(e) => setCopyOf(e.target.value.replace(/\D/g, ""))} />
                <Button disabled={busy || !copyOf} onClick={() => void setAsideAsCopy()}>
                  {w("unreadable.copy_set")}
                </Button>
              </div>
            )}
            <Button wide arrow disabled={busy} aria-describedby={why ? whyId : undefined} onClick={() => void saveAndNext()}>
              {w("unreadable.save_next")}
            </Button>
          </section>
        </div>
      )}

      {hardPages.length > 0 && (
        <section aria-labelledby={`${hardId}-h`}>
          <h2 id={`${hardId}-h`}>{w("unreadable.hard_title")}</h2>
          <p>{w("unreadable.hard_lead")}</p>
          <PageList caseId={caseId} pages={hardPages} />
        </section>
      )}
      {anyNoFacts && (
        <section aria-labelledby={`${hardId}-n`}>
          <h2 id={`${hardId}-n`}>{w("unreadable.no_facts_title")}</h2>
          <PageList caseId={caseId} pages={failedPages} title={w("unreadable.no_facts_failed")} />
          <PageList caseId={caseId} pages={emptyPages} title={w("unreadable.no_facts_empty")} />
        </section>
      )}
      {noFacts === null && <Notice tone="error">{w("unreadable.no_facts_error")}</Notice>}

      {queue.total > 0 && <details className="rd-pages">
        <summary>{w("unreadable.all_pages")}</summary>
      <nav aria-label={w("unreadable.queue")}>
        <ul className="rd-queue">
          {queue.pages.map((p) => (
            <li key={p.page_id}>
              <button type="button" className="rd-queue__item" aria-current={p.page_no === selected ? "true" : undefined} onClick={() => choose(p)}>
                <span className="rd-ref">{w("unreadable.queue_item", { page: p.page_no })}</span> {sourceLabel(pack, p.source_type)}
                {p.done && <span aria-hidden="true"> ✓</span>}
                {p.done && <span className="rd-sr"> {w("unreadable.queue_done")}</span>}
              </button>
            </li>
          ))}
        </ul>
      </nav>
      </details>}
    </div>
  );
}
