// Quiet time-keeping on every case screen (mounted by the case frame for any screen a pack step holds): every
// 30 seconds say which screen is open and how long since the last key or touch, while the tab is visible and
// was used in the last 5 minutes. The server decides what counts and which workflow step the screen belongs
// to; a refused beat is ignored.
import { useEffect } from "react";
import { api } from "../platform-client";
import { idleSeconds, isAway, onInput } from "./activity";

const BEAT_MS = 30_000;

/** Beats only while `screen` is set (a pack screen key); null keeps quiet. */
export function useTimeHeartbeat(caseId: string, screen: string | null): void {
  useEffect(() => {
    if (!screen) return undefined;
    let lastInput = Date.now();
    const unheard = onInput(() => {
      lastInput = Date.now();
    });
    const timer = window.setInterval(() => { // clock, not data: it sends the time, it reads nothing
      // Such a beat changes nothing on the server, so it is not sent: it would only keep a sleeping service awake.
      if (isAway(lastInput)) return;
      void api
        .POST("/v1/cases/{case_id}/time/heartbeat", {
          params: { path: { case_id: caseId } },
          body: { screen, visible: true, idle_seconds: idleSeconds(lastInput) },
        })
        .catch(() => undefined);
    }, BEAT_MS);
    return () => {
      window.clearInterval(timer);
      unheard();
    };
  }, [caseId, screen]);
}
