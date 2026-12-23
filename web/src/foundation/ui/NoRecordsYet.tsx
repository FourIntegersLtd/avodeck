import { t } from "../i18n";
import { screenPath } from "../lib/screens";
import { LinkButton } from "./Button";
import { Notice } from "./Notice";

export interface NoRecordsYetProps {
  caseId: string;
  /** The case's allowed actions; the link to add records needs `case.upload`. */
  actions?: string[] | null;
  title?: string;
  lead?: string;
  addLabel?: string;
  /** 1 when this is the whole screen, 3 inside one. */
  level?: 1 | 3;
}

/** A case with no records yet: says to add them first. */
export function NoRecordsYet({ caseId, actions, title, lead, addLabel, level = 1 }: NoRecordsYetProps) {
  const Heading = level === 1 ? "h1" : "h3";
  const add = actions?.includes("case.upload") ? screenPath("add_papers", { caseId }) : null;
  return (
    <div className="av-stack">
      <Heading>{title ?? t("ui.no_records.title")}</Heading>
      <Notice>
        <p>{lead ?? t("ui.no_records.lead")}</p>
      </Notice>
      {add && <LinkButton to={add}>{addLabel ?? t("ui.no_records.add")}</LinkButton>}
    </div>
  );
}
