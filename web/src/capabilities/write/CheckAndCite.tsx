// Flag `verify_at_cite` (decision 0039): a finding the expert has not checked yet is checked at the moment it is
// cited. The box shows the finding beside the page and the words it cites. "Yes, this is right" sends the
// reader's own check route (the server decides who may and what it accepts) and only then hands the checked
// finding back to be cited. Nothing is cited if the check is refused. The browser builds no quote (rule 2): the
// text cited is the one the server returns from the check.
import { useState } from "react";
import { errorMessage } from "../../foundation/lib/errors";
import { pageImage } from "../../foundation/lib/pageImageCache";
import { useResource } from "../../foundation/lib/useResource";
import { api, ApiError, ifMatch, unwrap, type Schemas } from "../../foundation/platform-client";
import { Button, Dialog, Notice, PageRef, PageViewer, pageViewAlt, TextField } from "../../foundation/ui";
import { versionTag } from "./shared";
import { w } from "./words";

export type Finding = Schemas["SuggestedFact"];
export type Checked = Schemas["FactOut"];

interface Props {
  caseId: string;
  finding: Finding;
  /** Whether this person may check findings (the server's `fact.verify`); the server still decides. */
  canCheck: boolean;
  /** The finding is now checked: cite it (the checked fact as the server returned it). */
  onChecked: (fact: Checked, finding: Finding) => void;
  /** The finding was set aside as not right. */
  onSetAside: (finding: Finding) => void;
  /** The finding changed since the workspace was read (412): read the workspace again so reopening sends the new version. */
  onStale: () => void;
  onClose: () => void;
}

function refusal(err: unknown): string {
  if (err instanceof ApiError && err.status === 422) return w("check.not_on_page");
  if (err instanceof ApiError && (err.status === 412 || err.code === "stale")) return w("check.changed");
  return errorMessage(err, {});
}

export function CheckAndCite({ caseId, finding, canCheck, onChecked, onSetAside, onStale, onClose }: Props) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(finding.value);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const page = useResource(() => pageImage(caseId, finding.page_no), [caseId, finding.page_no]);
  const words = useResource(
    () => unwrap(api.GET("/v1/cases/{case_id}/pages/{page_no}/words", { params: { path: { case_id: caseId, page_no: String(finding.page_no) } } })),
    [caseId, finding.page_no],
  );
  const cited = (words.data?.words ?? []).filter((x) => finding.word_ids.includes(x.word_id));

  const send = async (body: Schemas["VerifyIn"], then: (fact: Checked) => void) => {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const fact = await unwrap(
        api.POST("/v1/cases/{case_id}/facts/{fact_id}/verify", {
          params: { path: { case_id: caseId, fact_id: finding.fact_id } },
          headers: ifMatch(versionTag(finding.fact_version)),
          body,
        }),
      );
      then(fact);
    } catch (err) {
      if (err instanceof ApiError && (err.status === 412 || err.code === "stale")) onStale();
      setError(refusal(err));
      setBusy(false);
    }
  };

  const confirm = () => send({ action: "correct" }, (fact) => onChecked(fact, finding));
  const change = () => {
    const next = text.trim();
    if (!next) return setError(w("check.needs_text"));
    return send({ action: "edit", new_value: next, word_ids: finding.word_ids }, (fact) => onChecked(fact, finding));
  };
  const notRight = () => send({ action: "not_right" }, () => onSetAside(finding));

  return (
    <Dialog title={w("check.title")} onClose={onClose} className="av-write-check">
      <div className="av-stack">
        <p className="av-write-check__value">
          <span>{finding.value}</span> <PageRef page={finding.page_no} />
        </p>
        <PageViewer
          toolbar={false}
          pages={[
            {
              src: page.data ?? null,
              label: pageViewAlt(finding.page_no),
              children: cited.map((x) =>
                x.box ? (
                  <span
                    key={x.word_id}
                    aria-hidden="true"
                    className="av-write-mark"
                    style={{
                      left: `${(x.box.x0 ?? 0) * 100}%`,
                      top: `${(x.box.y0 ?? 0) * 100}%`,
                      width: `${((x.box.x1 ?? 0) - (x.box.x0 ?? 0)) * 100}%`,
                      height: `${((x.box.y1 ?? 0) - (x.box.y0 ?? 0)) * 100}%`,
                    }}
                  />
                ) : null,
              ),
            },
          ]}
        />
        <p className="av-write-check__words" role="group" aria-label={w("check.words")}>
          {cited.map((x) => x.text).join(" ")}
        </p>
        {error && <Notice tone="error">{error}</Notice>}
        {!canCheck ? (
          <>
            <Notice>
              <p>{w("check.not_allowed")}</p>
            </Notice>
            <div className="av-write-actions">
              <Button variant="secondary" onClick={onClose}>
                {w("check.close")}
              </Button>
            </div>
          </>
        ) : editing ? (
          <>
            {/* A finding is short; the server accepts up to 2000 (VerifyIn.new_value, api/app/features/reader/schemas.py). */}
            <TextField label={w("check.field")} name="new_value" value={text} maxLength={500}onChange={(e) => setText(e.target.value)} />
            <div className="av-write-actions">
              <Button busy={busy} onClick={change}>
                {w("check.save_change")}
              </Button>
              <Button variant="secondary" onClick={() => setEditing(false)}>
                {w("check.back")}
              </Button>
            </div>
          </>
        ) : (
          <div className="av-write-actions">
            <Button busy={busy} onClick={confirm}>
              {w("check.confirm")}
            </Button>
            <Button variant="secondary" onClick={() => setEditing(true)}>
              {w("check.change")}
            </Button>
            <Button variant="danger" onClick={notRight}>
              {w("check.not_right")}
            </Button>
          </div>
        )}
      </div>
    </Dialog>
  );
}
