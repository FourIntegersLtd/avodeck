import { useEffect } from "react";
import { Outlet, useLocation, useMatches, useNavigate } from "react-router-dom";
import { hasMessage, t } from "../foundation/i18n";
import { notePath } from "../foundation/lib/cameFrom";
import type { CaseScreenHandle } from "../foundation/lib/caseFrame";
import { UnsavedChangesProvider } from "../foundation/lib/unsavedChanges";
import { onSignedOut } from "../foundation/platform-client";

const OPEN_PATHS = ["/sign-in", "/reset-password", "/account/email/confirm"];

/** The words for each place's tab. A case screen is named by its route's screen key, never by the case. */
const PLACE_TITLES: Record<string, string> = {
  "/today": "app.nav.today",
  "/cases": "app.nav.cases",
  "/cases/new": "screens.new_case",
  "/profile": "app.nav.profile",
  "/help": "help.title",
  "/messages": "app.nav.messages",
  "/account": "account.title",
  "/support": "app.nav.support",
};

function useTabTitle(pathname: string) {
  const screen = useMatches()
    .map((m) => (m.handle as Partial<CaseScreenHandle> | undefined)?.screen)
    .filter(Boolean)
    .pop();
  const key = screen ? `screens.${screen}` : PLACE_TITLES[pathname.replace(/\/$/, "")];
  useEffect(() => {
    document.title = key && hasMessage(key) ? t("app.title", { page: t(key) }) : "Avodeck";
  }, [key]);
}

/** The top of the app: when the API says the session has ended, go back to sign in. */
export function Root() {
  const navigate = useNavigate();
  const location = useLocation();
  useEffect(() => notePath(location.pathname), [location.pathname]);
  useTabTitle(location.pathname);
  useEffect(
    () =>
      onSignedOut(() => {
        if (!OPEN_PATHS.includes(location.pathname)) navigate("/sign-in", { replace: true, state: { from: location.pathname } });
      }),
    [navigate, location.pathname],
  );
  return (
    <UnsavedChangesProvider>
      <Outlet />
    </UnsavedChangesProvider>
  );
}
