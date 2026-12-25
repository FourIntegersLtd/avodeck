import { useEffect, useState } from "react";
import { base64Of } from "../../foundation/lib/files";
import { api } from "../../foundation/platform-client";

/** How much of the picture must show, or how much of the screen it must fill, before the page counts as seen. */
const MOST = 0.6;
const STEPS = Array.from({ length: 21 }, (_, i) => i / 20);

function inView(hit: IntersectionObserverEntry): boolean {
  if (!hit.isIntersecting) return false;
  if (hit.intersectionRatio >= MOST) return true;
  const screenHeight = hit.rootBounds?.height || window.innerHeight;
  return (hit.intersectionRect?.height ?? 0) >= MOST * screenHeight;
}

const dataUrl = async (data: unknown) => (data ? `data:${(data as Blob).type || "image/jpeg"};base64,${await base64Of(data as Blob)}` : null);

/** A page's small picture, fetched from FastAPI and shown as a data: URL (the CSP allows no other image origin).
 * `full` shows the whole page, large enough to read, once it is in view: the server records a page as opened when it
 * sends the full picture, so it is never asked for before. Until then, or if there is none, the small one shows. */
export function Thumbnail({ caseId, pageNo, alt, className = "pl-thumb", full = false }: { caseId: string; pageNo: number; alt: string; className?: string; full?: boolean }) {
  const page = `${caseId}/${pageNo}`;
  const [small, setSmall] = useState<{ page: string; src: string } | null>(null);
  const [large, setLarge] = useState<{ page: string; src: string } | null>(null);
  const [seen, setSeen] = useState<string | null>(null); // the page that has been in view
  const [el, setEl] = useState<Element | null>(null);
  const wanted = full && seen === page;

  useEffect(() => {
    let live = true;
    api.GET("/v1/cases/{case_id}/pages/{page_no}/thumbnail", { params: { path: { case_id: caseId, page_no: pageNo } }, parseAs: "blob" })
      .then(({ data }) => dataUrl(data))
      .then((src) => live && src && setSmall({ page: `${caseId}/${pageNo}`, src }))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [caseId, pageNo]);

  useEffect(() => {
    if (!full || wanted || !el) return;
    if (typeof IntersectionObserver === "undefined") return setSeen(page); // a browser that cannot tell still shows the page
    const observer = new IntersectionObserver((hits) => hits.some(inView) && setSeen(page), { threshold: STEPS });
    observer.observe(el);
    return () => observer.disconnect();
  }, [full, wanted, el, page]);

  useEffect(() => {
    if (!wanted) return;
    let live = true;
    api.GET("/v1/cases/{case_id}/pages/{page_no}/image", { params: { path: { case_id: caseId, page_no: pageNo } }, parseAs: "blob" })
      .then(({ data }) => dataUrl(data))
      .then((src) => live && src && setLarge({ page: `${caseId}/${pageNo}`, src }))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [wanted, caseId, pageNo]);

  const src = [full ? large : null, small].find((p) => p?.page === page)?.src;
  return src ? <img ref={setEl} className={className} src={src} alt={alt} /> : <span ref={setEl} className={`${className} pl-thumb--empty`} role="img" aria-label={alt} />;
}
