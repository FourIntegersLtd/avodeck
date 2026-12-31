import { useEffect, useState } from "react";
import { useRouteError } from "react-router-dom";
import { t } from "../foundation/i18n";
import { isMissingScreenFile, reloadOnceForNewRelease } from "../foundation/lib/staleRelease";
import { Button, LinkButton } from "../foundation/ui";

/** Shown in place of the router's built-in error page. A screen file missing after a new release reloads
 * the page once (the address is already the page being opened); anything else gets a plain message and a way
 * back. `inCase`: shown inside the case frame, which already has the page's main area and its first heading. */
export function RouteError({ inCase = false }: { inCase?: boolean }) {
  const error = useRouteError();
  const [reloading, setReloading] = useState(() => isMissingScreenFile(error));

  useEffect(() => {
    if (reloading && !reloadOnceForNewRelease()) setReloading(false);
  }, [reloading]);

  const Frame = inCase ? "div" : "main";
  const Title = inCase ? "h2" : "h1";
  const frame = { className: "av-page av-stack", id: inCase ? undefined : "main" };
  if (reloading) {
    return (
      <Frame {...frame}>
        <p role="status">{t("app.new_release.body")}</p>
      </Frame>
    );
  }
  return (
    <Frame {...frame}>
      <Title>{t("app.route_error.title")}</Title>
      <p>{t("app.route_error.body")}</p>
      <Button onClick={() => window.location.reload()}>{t("app.route_error.action")}</Button>
      <LinkButton to="/today" variant="secondary">
        {t("app.not_found.action")}
      </LinkButton>
    </Frame>
  );
}
