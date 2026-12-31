// The part of Help that is not the form: things to try, the email address, and the terms and
// privacy policy the person agreed to (the same words as the "Before you start" gate).
import { useId, useState, type ComponentType } from "react";
import { t } from "../../foundation/i18n";
import { Button, TextLink } from "../../foundation/ui";
import { PrivacyContent } from "../account/legal/PrivacyContent";
import { TermsContent } from "../account/legal/TermsContent";
import { useLegalVocabulary, type LegalVocabulary } from "../account/legal/useLegalVocabulary";
import "../account/legal/legal.css";

const SUPPORT_EMAIL = "hello@avodeck.com";

function Words({ content: Content }: { content: ComponentType<{ vocabulary?: LegalVocabulary }> }) {
  return <Content vocabulary={useLegalVocabulary()} />;
}

function LegalPage({ title, content }: { title: string; content: ComponentType<{ vocabulary?: LegalVocabulary }> }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <div className="av-stack">
      <Button variant="quiet" aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)}>
        {title}
      </Button>
      {open && (
        <div id={id} role="region" aria-label={title} className="av-legal-panel__body">
          <Words content={content} />
        </div>
      )}
    </div>
  );
}

export function HelpGuidance() {
  return (
    <>
      <section className="av-stack" aria-labelledby="help-try">
        <h2 id="help-try">{t("help.try.title")}</h2>
        <p>{t("help.try.phone")}</p>
        <TextLink to="/account">{t("help.try.account")}</TextLink>
        <p>
          {t("help.email")}{" "}
          <a className="av-text-link" href={`mailto:${SUPPORT_EMAIL}`}>
            {SUPPORT_EMAIL}
          </a>
        </p>
      </section>
      <section className="av-stack" aria-labelledby="help-legal">
        <h2 id="help-legal">{t("help.legal.title")}</h2>
        <LegalPage title={t("account.legal.panels.terms.title")} content={TermsContent} />
        <LegalPage title={t("account.legal.panels.privacy.title")} content={PrivacyContent} />
      </section>
    </>
  );
}
