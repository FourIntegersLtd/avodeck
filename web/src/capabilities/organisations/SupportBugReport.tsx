// Report a bug or feature, on the support console (permissions.md "Avodeck staff"). Staff only: the server answers
// anyone else with 404. Screenshots can be attached only once they are confirmed free of patient data.
import { useEffect, useRef, useState, type FormEvent } from "react";
import { useLocation } from "react-router-dom";
import { cameFrom } from "../../foundation/lib/cameFrom";
import { base64Of } from "../../foundation/lib/files";
import { api, ApiError, unwrap, type Schemas } from "../../foundation/platform-client";
import { Button, Checkbox, IconTile, TextField, useFileDrop } from "../../foundation/ui";
import { MessageNotice, useAct, useRequestKey } from "./common";
import { w } from "./words";

type Part = Schemas["SupportBugReportCreate"]["app"];
type Kind = Schemas["SupportBugReportCreate"]["kind"];
type Shot = Schemas["SupportScreenshot"]; // `add` lets in only these types
const TYPES = ["image/png", "image/jpeg", "image/webp"];
const MAX_MB = 2;
const MAX_BYTES = MAX_MB * 1024 * 1024;
const MAX_SHOTS = 3;
const OWN = {
  invalid_screenshot: "organisations.bug.refused_file",
  screenshots_need_confirmation: "organisations.bug.need_tick",
  bug_report_not_sent: "organisations.bug.not_sent",
  invalid: "organisations.bug.check",
};

export function SupportBugReport({ onHidden }: { onHidden: () => void }) {
  const { pathname } = useLocation();
  const [message, setMessage] = useState("");
  const [page, setPage] = useState(() => cameFrom(pathname));
  const [kind, setKind] = useState<Kind>("bug");
  const [part, setPart] = useState<Part>("web");
  const [confirmed, setConfirmed] = useState(false);
  const [shots, setShots] = useState<File[]>([]);
  const key = useRequestKey();
  const send = useAct(OWN, { stepUp: false });
  const problem = (text: string) => send.setMessage({ tone: "error", text });
  const changed = () => {
    key.reset(); // a different report is a different request
    send.setMessage(null);
  };

  /** True when the files were attached. */
  const add = (picked: File[]) => {
    changed();
    const refuse = (text: string) => {
      problem(text);
      return false;
    };
    if (shots.length + picked.length > MAX_SHOTS) return refuse(w("bug.too_many", { max: MAX_SHOTS }));
    if (picked.some((f) => !TYPES.includes(f.type) || f.size > MAX_BYTES)) return refuse(w("bug.bad_file", { mb: MAX_MB }));
    setShots([...shots, ...picked]);
    return true;
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (message.trim().length < 10) return problem(w("bug.short"));
    const sent = await send.act(async () => {
      const screenshots = await Promise.all(shots.map(async (f) => ({ type: f.type as Shot["type"], data: await base64Of(f) })));
      const body = { kind, message: message.trim(), page: page.trim() || null, app: part, no_patient_data: confirmed, screenshots };
      try {
        return await unwrap(api.POST("/v1/support/bug-reports", { body, params: { header: key.header() } }));
      } catch (err) {
        if (err instanceof ApiError && err.status === 404) onHidden();
        throw err;
      }
    }, () => w("bug.sent"));
    if (sent) {
      key.reset();
      setMessage("");
      setShots([]);
      setConfirmed(false);
    }
  };

  return (
    <section aria-labelledby="bug-title" className="av-card av-org-card">
      <h2 id="bug-title">{w("bug.title")}</h2>
      <p>{w("bug.intro")}</p>
      <form className="av-stack" onSubmit={(e) => void submit(e)} noValidate>
        <div className="av-field">
          <label className="av-field__label" htmlFor="bug-kind">
            {w("bug.kind")}
          </label>
          <select id="bug-kind" className="av-input av-org-select" value={kind} onChange={(e) => { changed(); setKind(e.target.value === "feature" ? "feature" : "bug"); }}>
            <option value="bug">{w("bug.kind.bug")}</option>
            <option value="feature">{w("bug.kind.feature")}</option>
          </select>
        </div>
        <div className="av-field">
          <label className="av-field__label" htmlFor="bug-message">
            {w(kind === "feature" ? "bug.message.feature" : "bug.message")}
          </label>
          <textarea id="bug-message" className="av-textarea" maxLength={5000} value={message} onChange={(e) => { changed(); setMessage(e.target.value); }} />
        </div>
        <TextField label={w("bug.page")} name="page" autoComplete="off" maxLength={500} value={page} onChange={(e) => { changed(); setPage(e.target.value); }} />
        <div className="av-field">
          <label className="av-field__label" htmlFor="bug-app">
            {w("bug.app")}
          </label>
          <select id="bug-app" className="av-input av-org-select" value={part} onChange={(e) => { changed(); setPart(e.target.value === "api" ? "api" : "web"); }}>
            <option value="web">{w("bug.app.web")}</option>
            <option value="api">{w("bug.app.api")}</option>
          </select>
        </div>
        <Checkbox
          label={w("bug.no_patient_data")}
          checked={confirmed}
          onChange={(e) => {
            changed();
            setConfirmed(e.target.checked);
            if (!e.target.checked) setShots([]);
          }}
        />
        <ShotDrop
          shots={shots}
          confirmed={confirmed}
          busy={send.busy}
          onAdd={add}
          onRemove={(file) => {
            changed();
            setShots(shots.filter((f) => f !== file));
          }}
        />
        <MessageNotice message={send.message} />
        <Button type="submit" variant="secondary" busy={send.busy}>{w("bug.send")}</Button>
      </form>
    </section>
  );
}

interface ShotDropProps {
  shots: File[];
  /** The no-patient-data tick: without it the zone is off. */
  confirmed: boolean;
  busy: boolean;
  /** Says whether the files were attached. */
  onAdd: (files: File[]) => boolean;
  onRemove: (file: File) => void;
}

/** A drop zone that turns into a grid of thumbnails. */
function ShotDrop({ shots, confirmed, busy, onAdd, onRemove }: ShotDropProps) {
  const input = useRef<HTMLInputElement>(null);
  const off = !confirmed || busy;
  const zone = useRef<HTMLDivElement>(null);
  const next = useRef<HTMLButtonElement>(null);
  const refocus = useRef(false);
  // Adding or removing takes away the button that had focus: move it to the next add button, or the zone.
  useEffect(() => {
    if (!refocus.current) return;
    refocus.current = false;
    (next.current ?? zone.current)?.focus();
  }, [shots]);
  const add = (files: File[]) => {
    refocus.current = onAdd(files);
  };
  const { over, handlers } = useFileDrop(off, add);
  const open = () => input.current?.click();
  const help = shots.length === MAX_SHOTS ? w("bug.full", { max: MAX_SHOTS }) : w("bug.help", { max: MAX_SHOTS, mb: MAX_MB });

  return (
    <div ref={zone} tabIndex={-1} role="group" aria-label={w("bug.screenshots", { max: MAX_SHOTS })} className={`av-dropzone av-org-drop${over ? " av-dropzone--over" : ""}${confirmed ? "" : " av-org-drop--off"}`} {...handlers}>
      <input
        ref={input}
        type="file"
        hidden
        accept={TYPES.join(",")}
        multiple
        disabled={off}
        onChange={(e) => {
          const picked = Array.from(e.currentTarget.files ?? []);
          e.currentTarget.value = ""; // so the same file can be picked again
          if (picked.length) add(picked);
        }}
      />
      {shots.length === 0 ? (
        <button ref={next} type="button" className="av-org-drop__empty" disabled={off} onClick={open}>
          <IconTile>
            <UploadIcon />
          </IconTile>
          <span className="av-dropzone__title">{w("bug.drop")}</span>
          <span>{help}</span>
          {!confirmed && <strong>{w("bug.tick_first")}</strong>}
        </button>
      ) : (
        <>
          <ul className="av-org-shots" role="list">
            {shots.map((file, i) => (
              <li key={`${i}-${file.name}-${file.lastModified}`}>
                <Thumbnail file={file} alt={w("bug.screenshot_alt", { number: i + 1 })} />
                <button type="button" className="av-org-shots__remove" disabled={busy} aria-label={w("bug.remove_for", { name: file.name })} onClick={() => {
                  refocus.current = true;
                  onRemove(file);
                }}>
                  <span aria-hidden="true">✕</span>
                </button>
              </li>
            ))}
            {shots.length < MAX_SHOTS && (
              <li>
                <button ref={next} type="button" className="av-org-shots__add" disabled={off} onClick={open}>
                  <UploadIcon />
                  {w("bug.add")}
                </button>
              </li>
            )}
          </ul>
          <p>{help}</p>
        </>
      )}
      <p role="status" className="av-visually-hidden">
        {w("bug.count", { count: shots.length, max: MAX_SHOTS })}
      </p>
    </div>
  );
}

function UploadIcon() {
  return (
    <svg width="24" height="24" viewBox="0 0 24 24" aria-hidden="true" focusable="false" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M12 16V4M7 9l5-5 5 5M4 16v3a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-3" />
    </svg>
  );
}

function Thumbnail({ file, alt }: { file: File; alt: string }) {
  const [url, setUrl] = useState<string>();
  useEffect(() => {
    const made = URL.createObjectURL(file);
    setUrl(made);
    return () => URL.revokeObjectURL(made);
  }, [file]);
  return url ? <img src={url} alt={alt} /> : null;
}
