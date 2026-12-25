import { t } from "../i18n";
import { TextLink } from "./Links";

export interface PageLinksProps {
  caseId: string;
  pages: number[];
  title?: string;
  label?: (page: number) => string;
}

/** One link to each page, to open it in the reader. Nothing when there are no pages. */
export function PageLinks({ caseId, pages, title, label }: PageLinksProps) {
  if (pages.length === 0) return null;
  return (
    <>
      {title && <p>{title}</p>}
      <ul className="av-page-links">
        {pages.map((page) => (
          <li key={page}>
            <TextLink to={`/cases/${caseId}/read/${page}`}>{label ? label(page) : t("ui.page_link", { page })}</TextLink>
          </li>
        ))}
      </ul>
    </>
  );
}
