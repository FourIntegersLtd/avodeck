// The tray of clips kept from this case (decision 0040), newest first: the picture, the page it came from and the
// expert's name for it. Opening one goes to its page with the box outlined; a name can be changed; a clip can be
// removed from the list after a plain question (a figure already placed in a report keeps its picture).
import { useEffect, useState } from "react";
import { errorMessage } from "../../foundation/lib/errors";
import { Button, Menu, MenuItem } from "../../foundation/ui";
import { clipImage, removeClip, renameClip, type Clip } from "./clips";
import { w } from "./words";

interface Props {
  caseId: string;
  clips: Clip[];
  /** Asks the server for the list again (after a rename or a removal). */
  reload: () => void;
  onOpen: (clip: Clip) => void;
  /** The list is on its way, or could not be loaded: then an empty one says nothing about what was kept. */
  loading?: boolean;
  failed?: boolean;
}

function Thumb({ caseId, clip }: { caseId: string; clip: Clip }) {
  const [src, setSrc] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    clipImage(caseId, clip.id)
      .then((url) => live && setSrc(url))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [caseId, clip.id]);
  const alt = w("clips.thumb_alt", { page: clip.page_no });
  return src ? <img className="rd-cliptray__thumb" src={src} alt={alt} /> : <span className="rd-cliptray__thumb rd-cliptray__thumb--empty" role="img" aria-label={alt} />;
}

export function ClipsTray({ caseId, clips, reload, onOpen, loading = false, failed = false }: Props) {
  const [renaming, setRenaming] = useState<string | null>(null);
  const [asking, setAsking] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [problem, setProblem] = useState<string | null>(null);

  async function run(job: () => Promise<unknown>, done: () => void) {
    setProblem(null);
    try {
      await job();
    } catch (error) {
      setProblem(errorMessage(error));
      return;
    }
    done();
    reload();
  }

  return (
    <section className="rd-cliptray" aria-label={w("clips.tray_title")}>
      {problem && (
        <p className="rd-cliptray__problem" role="alert">
          {problem}
        </p>
      )}
      {clips.length === 0 ? (
        failed ? (
          <p className="rd-cliptray__problem" role="alert">
            {w("clips.tray_failed")}
          </p>
        ) : loading ? null : (
          <p className="rd-note">{w("clips.tray_empty")}</p>
        )
      ) : (
        <ul className="rd-cliptray__list">
          {clips.map((clip) => {
            const named = clip.label !== "";
            const who = named ? { name: clip.label } : { page: clip.page_no };
            return (
              <li key={clip.id} className="rd-cliptray__item">
                <Button variant="secondary" className="rd-cliptray__open" aria-label={w("clips.open", { ref: w("read.page_ref", { page: clip.page_no }), name: named ? clip.label : w("clips.unnamed") })} onClick={() => onOpen(clip)}>
                  <Thumb caseId={caseId} clip={clip} />
                  <span className="rd-cliptray__text">
                    <span className="rd-ref">{w("read.page_ref", { page: clip.page_no })}</span>{" "}
                    <span>{named ? clip.label : w("clips.unnamed")}</span>
                  </span>
                </Button>
                {renaming === clip.id ? (
                  <form
                    className="rd-cliptray__edit"
                    onSubmit={(e) => {
                      e.preventDefault();
                      void run(() => renameClip(caseId, clip.id, draft), () => setRenaming(null));
                    }}
                  >
                    <input className="rd-clipbar__name" type="text" maxLength={120} aria-label={w("clips.name")} value={draft} onChange={(e) => setDraft(e.target.value)} autoFocus />
                    <Button type="submit" variant="primary">
                      {w("clips.save_name")}
                    </Button>
                    <Button variant="outline" onClick={() => setRenaming(null)}>
                      {w("clips.cancel")}
                    </Button>
                  </form>
                ) : asking === clip.id ? (
                  <div className="rd-cliptray__edit" role="group" aria-label={w("clips.remove_ask")}>
                    <p>{w("clips.remove_ask")}</p>
                    <Button variant="danger" onClick={() => run(() => removeClip(caseId, clip.id), () => setAsking(null))}>
                      {w("clips.remove_yes")}
                    </Button>
                    <Button variant="outline" onClick={() => setAsking(null)}>
                      {w("clips.keep")}
                    </Button>
                  </div>
                ) : (
                  <div className="rd-cliptray__actions">
                    <Menu
                      label={named ? w("clips.actions", who) : w("clips.actions", { name: w("clips.unnamed") })}
                      noChevron
                      triggerClassName="av-button av-button--quiet rd-cliptray__more"
                      trigger={
                        <>
                          <span aria-hidden="true">…</span>
                          <span className="av-visually-hidden">{w("clips.actions", { name: named ? clip.label : w("read.page_alt", { page: clip.page_no }) })}</span>
                        </>
                      }
                    >
                      <MenuItem
                        onClick={() => {
                          setDraft(clip.label);
                          setAsking(null);
                          setRenaming(clip.id);
                        }}
                      >
                        {w("clips.rename")}
                      </MenuItem>
                      <MenuItem
                        onClick={() => {
                          setRenaming(null);
                          setAsking(clip.id);
                        }}
                      >
                        {w("clips.remove")}
                      </MenuItem>
                    </Menu>
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
