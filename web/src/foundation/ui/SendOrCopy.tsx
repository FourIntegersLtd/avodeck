import { useState, type ReactNode } from "react";
import { t } from "../i18n";
import { mail, mailtoLink } from "../lib/mail";
import { Button } from "./Button";
import { Notice } from "./Notice";

export interface SendOrCopyProps {
  subject: string;
  body: string;
  to?: (string | null | undefined)[];
  /** A `mailto:` link the API already built; otherwise one is made from `to`, `subject` and `body`. */
  href?: string;
  sendLabel?: string;
  copyLabel?: string;
  /** More buttons for the same row. */
  children?: ReactNode;
}

/** Send a drafted note from the expert's own email, or copy its words. Says whether copying worked. */
export function SendOrCopy({ subject, body, to = [], href, sendLabel, copyLabel, children }: SendOrCopyProps) {
  const [copied, setCopied] = useState<boolean | null>(null);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(`${subject}\n\n${body}`);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  };
  return (
    <>
      {copied === true && (
        <Notice tone="success">
          <p>{t("ui.note.copied")}</p>
        </Notice>
      )}
      {copied === false && (
        <Notice tone="error">
          <p>{t("ui.note.copy_failed")}</p>
        </Notice>
      )}
      <div className="av-row">
        <Button onClick={() => mail.open(href ?? mailtoLink(to, subject, body))}>{sendLabel ?? t("ui.note.send")}</Button>
        <Button variant="secondary" onClick={() => void copy()}>
          {copyLabel ?? t("ui.note.copy")}
        </Button>
        {children}
      </div>
    </>
  );
}
