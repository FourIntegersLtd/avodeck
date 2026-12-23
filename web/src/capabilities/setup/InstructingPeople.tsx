// S04: the people who instructed the expert. Each is shown with the email address their report goes to, and can
// be changed (saved by the page's one save button) or removed (after a question).
import { humanise, t } from "../../foundation/i18n";
import type { Schemas } from "../../foundation/platform-client";
import { Button, TextField } from "../../foundation/ui";
import { LinkAction, Select } from "./shared";
import { sw } from "./words";

type Person = Schemas["InstructingParty"];
export interface PersonEdit {
  before: Person;
  type_key: string;
  name: string;
  firm: string;
  email: string;
}

export const editOf = (p: Person): PersonEdit => ({
  before: p,
  type_key: p.type_key,
  name: p.name,
  firm: p.firm,
  email: p.email ?? "",
});

/** Only what differs from the saved person, so an unchanged save sends nothing. */
export function editChanges({ before, ...now }: PersonEdit): Schemas["InstructingPartyUpdate"] {
  const email = now.email.trim();
  return {
    ...(now.type_key !== before.type_key ? { type_key: now.type_key } : {}),
    ...(now.name.trim() !== before.name ? { name: now.name.trim() } : {}),
    ...(now.firm.trim() !== before.firm ? { firm: now.firm.trim() } : {}),
    ...(email !== (before.email ?? "") ? { email: email || null } : {}),
  };
}

interface Props {
  people: Person[];
  types: Schemas["CasePack"]["instructing_party_types"];
  editing: PersonEdit | null;
  errors: Record<string, string>;
  onEdit: (edit: PersonEdit | null) => void;
  onRemove: (person: Person) => void;
}

export function InstructingPeople({ people, types, editing, errors, onEdit, onRemove }: Props) {
  const bad = (key: string) => (errors[key] ? { error: errors[key] } : {});
  const type = (key: keyof Omit<PersonEdit, "before">) => (e: { target: { value: string } }) => {
    if (editing) onEdit({ ...editing, [key]: e.target.value });
  };
  return (
    <ul className="av-rows av-setup-plain">
      {people.map((p) =>
        editing?.before.id === p.id ? (
          <li key={p.id} className="av-stack">
            {types.length > 1 && (
              <Select
                label={t("setup.instructed.type")}
                value={editing.type_key}
                onChange={type("type_key")}
                options={types.map((o) => ({ value: o.key!, label: humanise(o.label!) }))}
              />
            )}
            <TextField
              label={t("setup.instructed.name")}
              name="edit_name"
              {...bad("edit.name")}
              value={editing.name}
              onChange={type("name")}
            />
            <TextField
              label={t("setup.instructed.firm")}
              name="edit_firm"
              {...bad("edit.firm")}
              value={editing.firm}
              onChange={type("firm")}
            />
            <TextField
              label={sw("details.their_email")}
              name="edit_email"
              type="email"
              {...bad("edit.email")}
              value={editing.email}
              onChange={type("email")}
            />
            <div>
              <LinkAction onClick={() => onEdit(null)}>{t("ui.cancel")}</LinkAction>
            </div>
          </li>
        ) : (
          <li key={p.id} className="av-row-item">
            <div className="av-row-item__text">
              <span>{t("setup.party_line", { name: p.name, firm: p.firm })}</span>
              <span className="av-muted">{p.email ?? sw("details.no_email")}</span>
            </div>
            <div className="av-row">
              <Button variant="quiet" aria-label={sw("details.change_person", { name: p.name })} onClick={() => onEdit(editOf(p))}>
                {sw("details.change")}
              </Button>
              <Button variant="danger" aria-label={sw("remove.named", { name: p.name })} onClick={() => onRemove(p)}>
                {sw("remove.yes")}
              </Button>
            </div>
          </li>
        ),
      )}
    </ul>
  );
}
