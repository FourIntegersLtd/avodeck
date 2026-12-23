// A screen that has just saved a read, a check or an answer says so, and the case's step bar counts again.
type Listener = (caseId: string) => void;
const listeners = new Set<Listener>();

export function caseProgressChanged(caseId: string): void {
  for (const listener of listeners) listener(caseId);
}

/** Returns a function that stops listening. */
export function onCaseProgressChanged(listener: Listener): () => void {
  listeners.add(listener);
  return () => void listeners.delete(listener);
}
