// A file link that saves the file and says so, instead of taking the tab away from Avodeck (N-045). The address
// stays on the link; a signed report asks for the code first, in the same place (rule 10).
import { useState, type MouseEvent, type ReactNode } from "react";
import { errorMessage } from "../../foundation/lib/errors";
import { saveBlob } from "../../foundation/lib/files";
import { useStepUp } from "../../foundation/lib/stepUp";
import { apiOrigin, unwrap } from "../../foundation/platform-client";
import { w } from "./words";

type Fetched = Parameters<typeof unwrap>[0];

export function DownloadLink({ path, load, name, className, children }: { path: string; load: () => Fetched; name: string; className: string; children: ReactNode }) {
  const stepUp = useStepUp();
  const [state, setState] = useState<"idle" | "busy" | "saved">("idle");
  const [error, setError] = useState<string | null>(null);
  const href = `${apiOrigin()}${path}`;
  const save = async (e: MouseEvent) => {
    e.preventDefault();
    if (state === "busy") return;
    setError(null);
    setState("busy");
    try {
      const blob = await stepUp(() => unwrap(load()));
      if (!blob) return setState("idle");
      saveBlob(blob as Blob, name);
      setState("saved");
    } catch (err) {
      setState("idle");
      setError(errorMessage(err));
    }
  };
  return (
    <>
      <a className={className} href={href} aria-busy={state === "busy" || undefined} onClick={save}>{children}</a>
      <span role="status" className="av-muted">{state === "saved" ? w("download.saved") : error}</span>
    </>
  );
}
