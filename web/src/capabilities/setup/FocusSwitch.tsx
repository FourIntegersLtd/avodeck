// S06 "Focus on the issues in this case" (decision 0039, amended): the expert's own switch for the case. It is shown only
// while the staff flag is on for the case (the server says `available`), so it can be changed again at any time. The server
// works out whether focused review is on; the browser shows that and sends the choice. Switching off deletes nothing.
import { useState } from "react";
import { t } from "../../foundation/i18n";
import { errorMessage } from "../../foundation/lib/errors";
import type { Resource } from "../../foundation/lib/useResource";
import { api, unwrap, type Schemas } from "../../foundation/platform-client";
import { Notice, ToggleSwitch, useBusy } from "../../foundation/ui";

export function FocusSwitch({ caseId, choice }: { caseId: string; choice: Resource<Schemas["FocusChoice"] | undefined> }) {
  const [error, setError] = useState<string | null>(null);
  const saving = useBusy();
  if (!choice.data?.available) return null;
  const on = choice.data.on;
  const change = (enabled: boolean) =>
    saving.run(async () => {
      setError(null);
      try {
        await unwrap(api.PUT("/v1/cases/{case_id}/focus-choice", { params: { path: { case_id: caseId } }, body: { enabled } }));
        choice.reload();
      } catch (err) {
        setError(errorMessage(err));
      }
    });
  return (
    <div className="av-stack av-focus-switch">
      <ToggleSwitch label={t("focus.choice.label")} checked={on} disabled={saving.busy} onChange={(next) => void change(next)} />
      <p className="av-muted">{t("focus.choice.help")}</p>
      {error && (
        <Notice tone="error">
          <p>{error}</p>
        </Notice>
      )}
    </div>
  );
}
