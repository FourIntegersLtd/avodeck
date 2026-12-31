// When the person counts as away, shared by the live stream (sse.ts) and the time heartbeat: a hidden tab, or
// no key, pointer, wheel or touch for 5 minutes. The server counts no time for such a tab either.
export const IDLE_LIMIT_S = 300;
const INPUTS = ["keydown", "pointerdown", "pointermove", "wheel", "touchstart"] as const;

/** Call `heard` on every input. Returns the way to stop. */
export function onInput(heard: () => void): () => void {
  INPUTS.forEach((name) => document.addEventListener(name, heard, { passive: true }));
  return () => INPUTS.forEach((name) => document.removeEventListener(name, heard));
}

export const idleSeconds = (lastInput: number) => Math.max(0, Math.round((Date.now() - lastInput) / 1000));

export const isAway = (lastInput: number) => document.visibilityState !== "visible" || idleSeconds(lastInput) > IDLE_LIMIT_S;
