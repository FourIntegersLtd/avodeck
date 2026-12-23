// The first screen of a full load: the brand header stays put while the app works out who you are.
import { t } from "../foundation/i18n";
import { Loading, Logo } from "../foundation/ui";

export function LoadingPage() {
  return (
    <>
      {/* Not a banner landmark: the app's own header is the banner once it arrives. No link: there may be no router yet. */}
      <div className="av-loading-head" data-testid="loading-head">
        <Logo to="none" />
      </div>
      <main className="av-page">
        <h1 className="av-visually-hidden">{t("app.name")}</h1>
        <Loading />
      </main>
    </>
  );
}
