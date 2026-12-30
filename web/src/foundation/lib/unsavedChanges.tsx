// One guard for work that has not been saved (typed or drawn): leaving the screen, going back or closing the
// tab asks first. A form says when it holds such work with `useUnsavedChanges(dirty)`. The router allows one
// blocker, so the provider holds it for every form on the screen.
import { createContext, useCallback, useContext, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { useBlocker, type Blocker } from "react-router-dom";
import { t } from "../i18n";
import { useConfirm } from "./confirm";

type Register = (id: string, dirty: boolean) => void;

const UnsavedContext = createContext<Register | null>(null);

/** Screens a person is sent to when the session ends: never held back. */
const ALWAYS_LEAVE = new Set(["/sign-in"]);

export function UnsavedChangesProvider({ children }: { children: ReactNode }) {
  // A ref, so a form that has just saved can leave in the same breath; the state only drives the tab listener.
  const held = useRef(new Set<string>());
  const [any, setAny] = useState(false);
  const register = useCallback<Register>((id, dirty) => {
    if (dirty) held.current.add(id);
    else held.current.delete(id);
    setAny(held.current.size > 0);
  }, []);
  const blocker = useBlocker(
    ({ currentLocation, nextLocation }) =>
      held.current.size > 0 && currentLocation.pathname !== nextLocation.pathname && !ALWAYS_LEAVE.has(nextLocation.pathname),
  );
  useEffect(() => {
    if (!any) return;
    const ask = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", ask);
    return () => window.removeEventListener("beforeunload", ask);
  }, [any]);
  return (
    <UnsavedContext.Provider value={register}>
      {children}
      {blocker.state === "blocked" && <LeaveQuestion blocker={blocker} />}
    </UnsavedContext.Provider>
  );
}

function LeaveQuestion({ blocker }: { blocker: Extract<Blocker, { state: "blocked" }> }) {
  const confirm = useConfirm();
  const asked = useRef(false);
  useEffect(() => {
    if (asked.current) return;
    asked.current = true;
    void confirm({
      title: t("ui.unsaved.title"),
      message: t("ui.unsaved.message"),
      confirmLabel: t("ui.unsaved.leave"),
      cancelLabel: t("ui.unsaved.stay"),
    }).then((leave) => (leave ? blocker.proceed() : blocker.reset()));
  }, [confirm, blocker]);
  return null;
}

/** Hold the screen while `dirty`. Outside the app (no provider) it does nothing. */
export function useUnsavedChanges(dirty: boolean): void {
  const id = useId();
  const register = useContext(UnsavedContext);
  useEffect(() => {
    register?.(id, dirty);
    return () => register?.(id, false);
  }, [register, id, dirty]);
}
