// S04 "Who is this about?": the person's own name, other names and date of birth. They go to the server to be
// sealed so the reading tools can hide them (rule 7); the server never shows them back, only whether they are
// saved. The boxes belong to the case details form, so what was typed stays on screen after its one save.
import type { ReactNode } from "react";
import { t } from "../../foundation/i18n";
import type { Schemas } from "../../foundation/platform-client";
import { Notice, TextField } from "../../foundation/ui";
import { Section } from "./shared";
import { sw } from "./words";

export interface Identity {
  name: string;
  other_names: string;
  born: string;
}

/** A date of birth written the way this reader writes dates, as the example beside the box. */
export const dateExample = (locale: string) =>
  new Intl.DateTimeFormat(locale, { day: "2-digit", month: "2-digit", year: "numeric" }).format(new Date(1961, 2, 4));

export function SubjectIdentity({
  subject,
  notes,
  locale,
  value,
  onChange,
  saved,
  errors,
  children,
}: {
  /** Whether a name and date of birth are already held; undefined until the server answers. */
  subject: Schemas["Subject"] | undefined;
  /** "From the letter" beside a box the letter filled. */
  notes: { name: string | undefined; born: string | undefined };
  locale: string;
  value: Identity;
  onChange: (value: Identity) => void;
  /** What this screen's last save recorded; `fresh` until the next edit. */
  saved: { dob: boolean; fresh: boolean } | null;
  errors: { name: string | undefined; born: string | undefined };
  children?: ReactNode;
}) {
  const recorded = saved !== null || subject?.identity_recorded === true;
  const dobRecorded = saved ? saved.dob : subject?.date_of_birth_recorded === true;
  const edit = (key: keyof Identity) => (e: { target: { value: string } }) => onChange({ ...value, [key]: e.target.value });
  return (
    <>
      {subject && (!recorded || !dobRecorded) && (
        <Notice tone="warning">
          <p>{t(recorded ? "setup.subject_identity.banner_dob" : "setup.subject_identity.banner")}</p>
        </Notice>
      )}
      <Section id="setup-subject-identity" title={t("setup.subject_identity.title")} intro={t("setup.subject_identity.intro")}>
        {recorded && <p>{t(dobRecorded ? "setup.subject_identity.saved" : "setup.subject_identity.saved_name_only")}</p>}
        <div className="av-stack">
          <TextField
            label={t("setup.subject_identity.name")}
            name="subject_name"
            {...(notes.name ? { hint: notes.name } : {})}
            autoComplete="off"
            {...(errors.name ? { error: errors.name } : {})}
            value={value.name}
            onChange={edit("name")}
          />
          <TextField
            label={t("setup.subject_identity.other_names")}
            hint={t("setup.subject_identity.other_names_hint")}
            name="subject_other_names"
            autoComplete="off"
            value={value.other_names}
            onChange={edit("other_names")}
          />
          <TextField
            label={t("setup.subject_identity.date_of_birth")}
            hint={`${t("setup.subject_identity.date_of_birth_hint")} ${sw("details.date_example", { date: dateExample(locale) })}${notes.born ? ` ${notes.born}` : ""}`}
            name="subject_date_of_birth"
            autoComplete="off"
            {...(errors.born ? { error: errors.born } : {})}
            value={value.born}
            onChange={edit("born")}
          />
          {children}
          {saved?.fresh && (
            <Notice tone="mint">
              <p>{t(saved.dob ? "setup.subject_identity.saved_now" : "setup.subject_identity.saved_now_no_dob")}</p>
            </Notice>
          )}
        </div>
      </Section>
    </>
  );
}
