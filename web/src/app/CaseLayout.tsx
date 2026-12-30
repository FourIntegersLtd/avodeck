import { useContext, useEffect, useRef } from "react";
import { Link, Navigate, useMatches, useOutlet, useParams } from "react-router-dom";
import { t } from "../foundation/i18n";
import { onCaseProgressChanged } from "../foundation/lib/caseProgress";
import { caseSubtitle, stepFor, type CaseFrame, type CaseScreenHandle } from "../foundation/lib/caseFrame";
import { firstScreenInCase, screenPath } from "../foundation/lib/screens";
import { caseActions } from "../foundation/lib/slots";
import { SessionContext } from "../foundation/lib/session";
import { useTimeHeartbeat } from "../foundation/lib/timeHeartbeat";
import { useResource } from "../foundation/lib/useResource";
import { useFocusOn } from "../foundation/lib/focus";
import { api, ApiError, unwrap } from "../foundation/platform-client";
import { CaseHeader, LinkButton, LoadError, Loading, Notice, usePlainShell } from "../foundation/ui";
import { WhereYouAre } from "./WhereYouAre";

/** A case's frame: its name and the pack's steps. Slices' case routes render inside it (the outlet),
 * get the case and pack from `useCaseFrame()`, and name their screen key in the route's handle. */
/** Where a bare case address opens: the case's home when a slice registers one, else the first registered screen
 * inside the case of the step the case is at. */
export function caseHome(frame: Pick<CaseFrame, "item" | "pack">): string | null {
  const stage = frame.item.stage;
  const steps = frame.pack.workflow_steps as Array<{ key: string; screens?: string[] }>;
  return firstScreenInCase(["case_home"], frame.item.id) ?? firstScreenInCase(steps.find((s) => s.key === stage)?.screens, frame.item.id);
}

/** The address names no case this person can see: 404, or 422 for an id that is not one (the only input). */
const noSuchCase = (error: unknown) => error instanceof ApiError && (error.status === 404 || error.status === 422);

function NoSuchCase() {
  usePlainShell();
  return (
    <Notice tone="error">
      <p>{t("app.case.not_found")}</p>
      <Link to={screenPath("cases") ?? "/cases"} className="av-text-link">
        {t("ui.case_header.cases")}
      </Link>
    </Notice>
  );
}

export function CaseLayout() {
  const { caseId = "" } = useParams();
  const found = useResource(
    async () => {
      const path = { params: { path: { case_id: caseId } } };
      const [item, pack] = await Promise.all([unwrap(api.GET("/v1/cases/{case_id}", path)), unwrap(api.GET("/v1/cases/{case_id}/pack", path))]);
      return { item, pack };
    },
    [caseId],
  );
  const frame: CaseFrame | undefined = found.data && { ...found.data, reload: found.reload };
  const outlet = useOutlet(frame);
  const screenKey = useMatches()
    .map((m) => (m.handle as Partial<CaseScreenHandle> | undefined)?.screen)
    .filter(Boolean)
    .pop();
  // Pages read so far: shown on the reading step and on the case home. The bar is fine without it.
  const progress = useResource(() => unwrap(api.GET("/v1/cases/{case_id}/progress", { params: { path: { case_id: caseId } } })), [caseId, screenKey], { cache: "app/CaseLayout#CaseLayout:progress" });
  // Per-step progress for every pill, counted by the server from the case's own records.
  const stepProgress = useResource(() => unwrap(api.GET("/v1/cases/{case_id}/steps/progress", { params: { path: { case_id: caseId } } })), [caseId, screenKey], { cache: "app/CaseLayout#CaseLayout:stepProgress" });
  const recount = useRef(() => {});
  recount.current = () => {
    progress.reload();
    stepProgress.reload();
  };
  useEffect(() => onCaseProgressChanged((id) => id === caseId && recount.current()), [caseId]);
  // Time is kept on every screen a pack step holds; the server decides what counts and which step it is.
  useTimeHeartbeat(caseId, found.data && screenKey && stepFor(found.data.pack, screenKey) ? screenKey : null);
  // The issues and their dates are at hand from every step while focused review is on (FR-15); asked only when the
  // case's pack has that screen.
  const hasIssues = found.data?.pack.workflow_steps.some((s) => (s.screens as string[] | undefined)?.includes("issues"));
  const issuesOn = useFocusOn(hasIssues ? caseId : undefined);
  const me = useContext(SessionContext)?.me;
  const person = me && (me.person.full_name || me.person.email);
  // While the case loads (or fails to) the bar still shows the logo and the avatar: it is the only bar.
  if (found.error || !found.data) {
    return (
      <>
        {!noSuchCase(found.error) && <CaseHeader bar steps={[]} person={person} />}
        <div className="av-page">{!found.error ? <Loading /> : noSuchCase(found.error) ? <NoSuchCase /> : <LoadError onRetry={found.reload} />}</div>
      </>
    );
  }
  const { item, pack } = found.data;
  const home = outlet ? null : caseHome(found.data);
  if (home) return <Navigate to={home} replace />;
  const homePath = firstScreenInCase(["case_home"], caseId);
  const pills = Object.fromEntries(
    (stepProgress.data?.steps ?? []).flatMap((s) => (s.percent === null || s.done === null || s.total === null ? [] : [[s.key, { done: s.done, total: s.total, percent: s.percent, finished: s.finished }]])),
  );
  const counts = progress.data;
  const actions = caseActions({
    caseId,
    status: item.status,
    served: item.status === "served",
    onHold: item.on_hold,
    allowedActions: item.allowed_actions,
    isNamedExpert: !!me && me.person.id === item.named_expert_id,
    orgRole: me?.memberships.find((m) => m.organisation_id === item.organisation_id)?.role ?? null,
  });
  return (
    <>
      <CaseHeader
        bar
        caseId={caseId}
        steps={pack.workflow_steps as Array<{ key: string; screens?: string[] }>}
        current={stepFor(pack, screenKey)}
        screen={screenKey}
        served={item.ever_served}
        hidden={issuesOn || screenKey === "issues" ? [] : ["issues"]}
        always={issuesOn ? ["issues"] : []}
        title={
          <h1 className="av-case-bar__title">
            {homePath ? (
              <Link to={homePath} className="av-case-bar__title-link">
                {item.label}
              </Link>
            ) : (
              item.label
            )}
          </h1>
        }
        subtitle={caseSubtitle(item, pack)}
        progress={pills}
        screenWords={{ expert_meeting: String((pack.vocabulary as Record<string, unknown>).expert_meeting ?? "") }}
        person={person}
        actions={actions}
      />
      {outlet ?? (
        <div className="av-page av-stack">
          {counts && <WhereYouAre caseId={caseId} read={counts.read} total={counts.total} locale={pack.locale} />}
          <Notice>
            <p>{t("app.case.coming")}</p>
          </Notice>
          <LinkButton to="/today" variant="secondary">
            {t("app.case.back")}
          </LinkButton>
        </div>
      )}
    </>
  );
}
