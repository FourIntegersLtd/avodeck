// S04 case details: one form with one save button (decision 0046). What the letter says is filled in, marked as
// from the letter and saved only when the expert saves. Labels and choices come from the case's packs; the server
// decides everything. The letter upload and the look-up for an earlier case are their own actions.
import { useEffect, useRef, useState, type ChangeEvent, type FormEvent } from "react";
import { useLocation, useParams } from "react-router-dom";
import { humanise, t } from "../../foundation/i18n";
import { formatDay } from "../../foundation/i18n/dates";
import { caseProgressChanged } from "../../foundation/lib/caseProgress";
import { useConfirm } from "../../foundation/lib/confirm";
import { errorMessage, fieldErrors } from "../../foundation/lib/errors";
import { useSession } from "../../foundation/lib/session";
import { useOnCaseChange } from "../../foundation/lib/sse";
import { useResource } from "../../foundation/lib/useResource";
import { UploadStatus } from "../../foundation/lib/UploadControls";
import { useUpload } from "../../foundation/lib/useUpload";
import { api, ApiError, ifMatch, unwrap, type Schemas } from "../../foundation/platform-client";
import {
  Button,
  DictationBox,
  LinkButton,
  LoadError,
  Loading,
  Notice,
  Spinner,
  StaleChoice,
  TextField,
  useBusy,
} from "../../foundation/ui";
import { editChanges, InstructingPeople, type PersonEdit } from "./InstructingPeople";
import { addLetter, Choice, FileButton, LinkAction, packWord, partyWords, Section, Select, uploadFile, useRefused, withEtag, type Option } from "./shared";
import { dateExample, SubjectIdentity, type Identity } from "./SubjectIdentity";
import { sw } from "./words";

const trackLabel = (key: string) => t(`setup.court_track.${key}`, {}, humanise(key));

/** Not every case goes to court, so the tracks always end with a plain "no track" answer. */
const NO_TRACK = "none";
const trackOptions = (keys: string[]): Option[] => [
  ...keys.map((k) => ({ value: k, label: trackLabel(k) })),
  { value: NO_TRACK, label: t("setup.case.no_track") },
];
const trackSent = (value: string | null) => (value === NO_TRACK ? null : value);

type Form = {
  label: string;
  due_date: string;
  party_role: string | null;
  court_track: string | null;
  instructing_party_type: string | null;
  subject_status: string | null;
};

const formOf = (c: Schemas["Case"]): Form => ({
  label: c.label,
  due_date: c.due_date ?? "",
  party_role: c.party_role,
  court_track: c.court_track,
  instructing_party_type: c.instructing_party_type,
  subject_status: c.subject_status ?? null,
});

const bodyOf = (f: Form): Schemas["CaseUpdate"] => ({
  ...f,
  label: f.label.trim(),
  due_date: f.due_date || null,
  court_track: trackSent(f.court_track),
});

/** Today in this browser, as the date box writes it. */
const today = () => new Date().toLocaleDateString("en-CA");

export function CaseDetails() {
  const { caseId = "" } = useParams();
  const path = { params: { path: { case_id: caseId } } };
  const found = useResource(async () => {
    const [item, pack] = await Promise.all([
      withEtag(api.GET("/v1/cases/{case_id}", path)),
      unwrap(api.GET("/v1/cases/{case_id}/pack", path)),
    ]);
    const place = await unwrap(api.GET("/v1/jurisdictions/{code}", { params: { path: { code: item.data.jurisdiction } } }));
    return { item, pack, place };
  }, [caseId]);
  if (found.error)
    return (
      <div className="av-page">
        <LoadError onRetry={found.reload} />
      </div>
    );
  if (!found.data)
    return (
      <div className="av-page">
        <Loading />
      </div>
    );
  return <DetailsView caseId={caseId} {...found.data} />;
}

interface Props {
  caseId: string;
  item: { data: Schemas["Case"]; etag: string };
  pack: Schemas["CasePack"];
  place: Schemas["JurisdictionSummary"];
}

const NOBODY = { name: "", firm: "", email: "" };

/** The suggested date of birth written in the pack's date order, which is how the server reads the box. */
const bornShown = (iso: string, locale: string) =>
  new Intl.DateTimeFormat(locale, { day: "2-digit", month: "2-digit", year: "numeric", timeZone: "UTC" }).format(new Date(iso));

const same = (a: string, b: string) => a.trim().toLowerCase() === b.trim().toLowerCase();

function DetailsView({ caseId, item, pack, place }: Props) {
  const path = { params: { path: { case_id: caseId } } };
  const locale = useSession().me?.person.locale ?? pack.locale;
  const vocabulary = place.vocabulary;
  const words = partyWords(pack);
  const types = pack.instructing_party_types;
  const statuses = Object.entries((vocabulary.subject_statuses ?? {}) as Record<string, string>);

  const [saved, setSaved] = useState(item);
  const [form, setForm] = useState<Form>(formOf(item.data));
  const [person, setPerson] = useState(NOBODY);
  const [typeKey, setTypeKey] = useState(types[0]?.key ?? "");
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<PersonEdit | null>(null);
  const confirm = useConfirm();
  const [others, setOthers] = useState([""]);
  const [identity, setIdentity] = useState<Identity>({ name: "", other_names: "", born: "" });
  const [identitySaved, setIdentitySaved] = useState<{ dob: boolean; fresh: boolean } | null>(null);
  const [oral, setOral] = useState({ text: "", on: "" });
  const [message, setMessage] = useState<{ tone: "success" | "error"; text: string } | null>(null);
  const [stale, setStale] = useState<{ data: Schemas["Case"]; etag: string } | null>(null);
  const {
    errors,
    refuse: setErrors,
    area,
    fixed,
  } = useRefused({
    "case.label": form.label,
    "case.due_date": form.due_date,
    "instructing.name": person.name,
    "instructing.firm": person.firm,
    "instructing.email": person.email,
    "edit.name": editing?.name ?? "",
    "edit.firm": editing?.firm ?? "",
    "edit.email": editing?.email ?? "",
    "party.name": others[0] ?? "",
    "identity.name": identity.name,
    "identity.date_of_birth": identity.born,
    "oral.text": oral.text,
    "oral.received_on": oral.on,
  });
  const sent = useRef({ identity: "", oral: "", decided: new Set<string>() });
  const touched = useRef(new Set<string>());

  const parties = useResource(() => unwrap(api.GET("/v1/cases/{case_id}/parties", path)), [caseId]);
  const instructing = useResource(() => unwrap(api.GET("/v1/cases/{case_id}/instructing-parties", path)), [caseId]);
  const prefill = useResource(
    () => unwrap(api.GET("/v1/cases/{case_id}/prefill", { params: { ...path.params, query: { open: true } } })),
    [caseId],
  );
  const subject = useResource(
    () => unwrap(api.GET("/v1/cases/{case_id}/subject", path)),
    ["subject", caseId],
  );
  const reading = prefill.data?.reading ?? false;
  useOnCaseChange(reading ? caseId : null, prefill.reload);
  const suggestions = prefill.data?.suggestions ?? [];
  const suggested = (field: string) => suggestions.find((s) => s.field === field)?.value;
  const allSuggested = (field: string) => suggestions.filter((s) => s.field === field).map((s) => s.value);
  const born = suggested("subject_date_of_birth");
  const letterBorn = born ? bornShown(born, pack.locale) : "";
  const current = instructing.data?.current ?? [];
  const showPerson = adding || (Boolean(instructing.data) && current.length === 0);
  const otherSide = (parties.data ?? []).filter((p) => p.role_key === "other_side");

  // What the letter says fills a box that is empty and that nobody has typed in.
  useEffect(() => {
    const free = (key: string) => !touched.current.has(key);
    setForm((f) => {
      const next = { ...f };
      for (const key of ["due_date", "party_role", "court_track"] as const) {
        const value = suggested(key);
        if (value && !next[key] && free(key)) next[key] = value;
      }
      return next;
    });
    const name = suggested("instructing_party_name");
    if (name && free("name")) setPerson((p) => (p.name ? p : { ...p, name }));
    const type = suggested("instructing_party_type");
    if (type && free("type")) setTypeKey(type);
    const firm = suggested("instructing_party_firm");
    if (firm && free("firm")) setPerson((p) => (p.firm ? p : { ...p, firm }));
    // eslint-disable-next-line react-hooks/exhaustive-deps -- runs when the server answers; `suggested` reads that answer
  }, [prefill.data]);

  // The other side and who the case is about are filled once it is known what is already recorded.
  useEffect(() => {
    if (!parties.data || touched.current.has("others")) return;
    const names = allSuggested("other_side_name").filter((n) => !otherSide.some((p) => same(p.name, n)));
    if (names.length) setOthers((o) => (o.some((v) => v.trim()) ? o : names));
    // eslint-disable-next-line react-hooks/exhaustive-deps -- runs when the server answers
  }, [prefill.data, parties.data]);
  useEffect(() => {
    if (!subject.data || touched.current.has("identity")) return;
    const name = subject.data.identity_recorded ? "" : (suggested("subject_name") ?? "");
    const dob = subject.data.date_of_birth_recorded ? "" : letterBorn;
    setIdentity((i) => ({ ...i, name: i.name || name, born: i.born || dob }));
    // eslint-disable-next-line react-hooks/exhaustive-deps -- runs when the server answers
  }, [prefill.data, subject.data]);

  const set = <K extends keyof Form>(key: K, value: Form[K]) => {
    touched.current.add(key);
    setForm((f) => ({ ...f, [key]: value }));
  };
  const typePerson = (key: keyof typeof NOBODY) => (e: { target: { value: string } }) => {
    touched.current.add(key);
    setPerson((p) => ({ ...p, [key]: e.target.value }));
  };

  /** "From the letter", or what the letter says when the box says something else. */
  const fromLetter = (field: string, value: string, shown: (v: string) => string) => {
    const s = suggested(field);
    if (!s) return undefined;
    return s === value ? sw("details.from_letter") : sw("details.letter_says", { value: shown(s) });
  };
  const dueHint = [
    form.due_date && form.due_date < today() ? sw("details.date_passed") : undefined,
    fromLetter("due_date", form.due_date, (v) => formatDay(v, locale)),
  ]
    .filter(Boolean)
    .join(" ");
  const hint = (text: string | undefined) => (text ? { hint: text } : {});
  const bad = (key: string) => (errors[key] ? { error: errors[key] } : {});

  const gaps = () => {
    const found: Record<string, string> = {};
    if (!form.label.trim()) found["case.label"] = sw("new_case.need_name");
    if (showPerson && (person.name.trim() || person.firm.trim() || person.email.trim())) {
      if (!person.name.trim()) found["instructing.name"] = sw("details.need_their_name");
      if (!person.firm.trim()) found["instructing.firm"] = sw("details.need_firm");
    }
    if (editing && !editing.name.trim()) found["edit.name"] = sw("details.need_their_name");
    if (editing && !editing.firm.trim()) found["edit.firm"] = sw("details.need_firm");
    // A date of birth only the letter put there is not the expert's typing: it never holds up the save.
    const typedBorn = identity.born.trim() !== letterBorn && identity.born.trim() !== "";
    if ((identity.other_names.trim() || typedBorn) && !identity.name.trim())
      found["identity.name"] = sw("details.need_their_name");
    if (oral.text.trim() && !oral.on) found["oral.received_on"] = sw("details.need_date");
    if (oral.on && !oral.text.trim()) found["oral.text"] = sw("details.need_told");
    return found;
  };

  /** Records what the expert did with each suggestion, now that the value is saved. */
  const decide = async () => {
    const kept: Partial<Record<string, string>> = {
      due_date: form.due_date,
      party_role: form.party_role ?? "",
      court_track: form.court_track ?? "",
      instructing_party_name: showPerson ? person.name.trim() : "",
      instructing_party_type: showPerson && person.name.trim() ? typeKey : "",
    };
    const named = identity.name.trim();
    kept.instructing_party_firm = showPerson && person.name.trim() ? person.firm.trim() : "";
    kept.subject_name = named;
    kept.subject_date_of_birth = named ? (identity.born.trim() === letterBorn ? (born ?? "") : identity.born.trim()) : "";
    const against = [...others, ...otherSide.map((p) => p.name)];
    for (const s of suggestions) {
      // Each name on the other side is its own suggestion; one the expert took out is dismissed.
      const value =
        // The client types do not list the newer fields yet.
        (s.field as string) === "other_side_name"
          ? against.some((n) => same(n, s.value))
            ? s.value
            : touched.current.has("others")
              ? "removed"
              : ""
          : kept[s.field];
      if (!value || sent.current.decided.has(s.id)) continue;
      await unwrap(
        api.PATCH("/v1/cases/{case_id}/prefill/{suggestion_id}", {
          params: { path: { case_id: caseId, suggestion_id: s.id } },
          body: { decision: value === s.value ? "accepted" : "dismissed" },
        }),
      );
      sent.current.decided.add(s.id);
    }
  };

  const send = async (etag: string) => {
    setMessage(null);
    const found = gaps();
    setErrors(found);
    if (Object.keys(found).length) {
      setMessage({ tone: "error", text: t("errors.check_fields") });
      return;
    }
    // The part being sent, so that a refusal is shown beside its boxes.
    let part = "case";
    try {
      if (JSON.stringify(bodyOf(form)) !== JSON.stringify(bodyOf(formOf(saved.data)))) {
        const next = await withEtag(
          api.PATCH("/v1/cases/{case_id}", { ...path, body: bodyOf(form), headers: ifMatch(etag) }),
        );
        setSaved(next);
      }
      setStale(null);
      part = "edit";
      if (editing) {
        const changes = editChanges(editing);
        if (Object.keys(changes).length) {
          await unwrap(
            api.PATCH("/v1/cases/{case_id}/instructing-parties/{ip_id}", {
              params: { path: { case_id: caseId, ip_id: editing.before.id } },
              body: changes,
              headers: ifMatch(`"${editing.before.version}"`),
            }),
          );
          instructing.reload();
        }
        setEditing(null);
      }
      part = "instructing";
      if (showPerson && person.name.trim()) {
        const email = person.email.trim();
        await unwrap(
          api.POST("/v1/cases/{case_id}/instructing-parties", {
            ...path,
            body: { type_key: typeKey, name: person.name.trim(), firm: person.firm.trim(), ...(email ? { email } : {}) },
          }),
        );
        setPerson(NOBODY);
        setAdding(false);
        instructing.reload();
      }
      part = "party";
      const names = others.map((n) => n.trim()).filter(Boolean);
      for (const name of names) {
        await unwrap(api.POST("/v1/cases/{case_id}/parties", { ...path, body: { role_key: "other_side", name } }));
        setOthers((o) => o.filter((x) => x.trim() !== name));
      }
      if (names.length) {
        setOthers([""]);
        parties.reload();
      }
      part = "identity";
      const who = JSON.stringify(identity);
      if (identity.name.trim() && who !== sent.current.identity) {
        await unwrap(
          api.PUT("/v1/cases/{case_id}/subject/identity", {
            ...path,
            body: {
              name: identity.name.trim(),
              other_names: identity.other_names.split(",").map((o) => o.trim()).filter(Boolean),
              date_of_birth: identity.born.trim() || null,
            },
          }),
        );
        sent.current.identity = who;
        setIdentitySaved({ dob: identity.born.trim() !== "", fresh: true });
      }
      part = "decision";
      await decide();
      part = "oral";
      const told = JSON.stringify(oral);
      if (oral.text.trim() && told !== sent.current.oral) {
        await unwrap(
          api.PUT("/v1/cases/{case_id}/oral-instructions", { ...path, body: { received_on: oral.on, text: oral.text } }),
        );
        sent.current.oral = told;
      }
      setMessage({ tone: "success", text: t("setup.saved") });
      caseProgressChanged(caseId);
    } catch (err) {
      if (part === "case" && err instanceof ApiError && err.code === "stale") {
        // Fetch what is saved now so the expert can choose; their typing stays in the form.
        try {
          setStale(await withEtag(api.GET("/v1/cases/{case_id}", path)));
          return;
        } catch {
          /* fall through to the plain message */
        }
      }
      if (part === "edit" && editing && err instanceof ApiError && err.code === "stale") {
        // Keep the typing; the next save is made against what is saved now.
        const list = await unwrap(api.GET("/v1/cases/{case_id}/instructing-parties", path)).catch(() => null);
        const now = list?.current.find((p) => p.id === editing.before.id);
        instructing.reload();
        if (now) {
          setEditing({ ...editing, before: now });
          const line = [now.name, now.firm, now.email ?? sw("details.no_email")].join(", ");
          setMessage({ tone: "error", text: sw("details.person_changed", { saved: line }) });
          return;
        }
        setEditing(null);
      }
      const invalid: Record<string, string> = {
        case: "setup.case.invalid",
        decision: "setup.case.invalid",
        edit: "setup.instructed.invalid",
        instructing: "setup.instructed.invalid",
        party: "setup.case.invalid",
        identity: "setup.subject_identity.invalid",
        oral: "setup.oral.invalid",
      };
      const refused = fieldErrors(err, { email: "setup.details.bad_email" }, { invalid: invalid[part]! });
      const lines = Object.entries(refused.fields).map(([k, v]) => [`${part}.${k}`, k === "date_of_birth" ? sw("details.bad_born", { date: dateExample(locale) }) : v]);
      setErrors(Object.fromEntries(lines));
      setMessage({ tone: "error", text: refused.summary ?? errorMessage(err) });
    }
  };
  const remove = async (p: Schemas["InstructingParty"]) => {
    const yes = await confirm({
      title: sw("remove.title", { name: p.name }),
      message: sw("details.remove_person"),
      confirmLabel: sw("remove.yes"),
      danger: true,
    });
    if (!yes) return;
    setMessage(null);
    try {
      await unwrap(
        api.DELETE("/v1/cases/{case_id}/instructing-parties/{ip_id}", {
          params: { path: { case_id: caseId, ip_id: p.id } },
        }),
      );
      caseProgressChanged(caseId);
    } catch (err) {
      setMessage({ tone: "error", text: errorMessage(err) });
    }
    instructing.reload();
  };
  const sending = useBusy();
  const save = (e: FormEvent) => {
    e.preventDefault();
    void sending.run(() => send(saved.etag));
  };

  return (
    <div className="av-page av-setup-page av-stack">
      <div className="av-setup-title">
        <h1>{t("setup.details.title")}</h1>
        <p className="av-muted av-setup-lead">{t("setup.details.intro")}</p>
      </div>
      <Letter caseId={caseId} />
      <SamePerson caseId={caseId} jurisdiction={saved.data.jurisdiction} identifierName={typeof vocabulary.subject_identifier === "string" ? vocabulary.subject_identifier : undefined} />
      <div ref={area}>
      <form
        className="av-stack"
        noValidate
        onSubmit={save}
        onKeyDown={(e) => {
          // One Enter must not save fifteen boxes at once (A-08); the buttons still work from the keyboard.
          if (e.key === "Enter" && e.target instanceof HTMLInputElement) e.preventDefault();
        }}
      >
        <Section id="setup-read" title={sw("details.read_title")} intro={sw("details.read_intro")}>
          {reading && (
            <Notice>
              <p className="av-row">
                <Spinner />
                {t("setup.letter.reading")}
              </p>
            </Notice>
          )}
          <div className="av-stack av-setup-form">
            <TextField
              label={t("setup.case.label")}
              name="label"
              maxLength={200}
              {...bad("case.label")}
              value={form.label}
              onChange={(e) => set("label", e.target.value)}
            />
            <Choice
              legend={t("setup.case.side")}
              name="party_role"
              {...hint(fromLetter("party_role", form.party_role ?? "", (v) => packWord(words, v)))}
              value={form.party_role}
              onChange={(v) => set("party_role", v)}
              options={pack.party_roles.map((r) => ({ value: r.key!, label: humanise(r.label!) }))}
            />
            {place.court_tracks.length > 0 && (
              <Choice
                legend={t("setup.case.track")}
                name="court_track"
                segmented
                {...hint(fromLetter("court_track", form.court_track ?? "", trackLabel))}
                value={form.court_track}
                onChange={(v) => set("court_track", v)}
                options={trackOptions(place.court_tracks)}
              />
            )}
            <TextField
              label={t("setup.case.due")}
              name="due_date"
              type="date"
              {...hint(dueHint)}
              {...bad("case.due_date")}
              value={form.due_date}
              onChange={(e) => set("due_date", e.target.value)}
            />
          </div>
        </Section>
        <Section id="setup-instructed" title={t("setup.instructed.title")}>
          {current.length > 0 && (
            <InstructingPeople
              people={current}
              types={types}
              editing={editing}
              errors={errors}
              onEdit={setEditing}
              onRemove={(p) => void remove(p)}
            />
          )}
          {instructing.data?.joint && (
            <Notice>
              <p>{t("setup.instructed.joint")}</p>
            </Notice>
          )}
          {showPerson ? (
            <div className="av-stack">
              {types.length > 1 && (
                <Select
                  label={t("setup.instructed.type")}
                  value={typeKey}
                  onChange={(e) => {
                    touched.current.add("type");
                    setTypeKey(e.target.value);
                  }}
                  options={types.map((p) => ({ value: p.key!, label: humanise(p.label!) }))}
                />
              )}
              <TextField
                label={t("setup.instructed.name")}
                name="instructing_name"
                {...hint(fromLetter("instructing_party_name", person.name, (v) => v))}
                {...bad("instructing.name")}
                value={person.name}
                onChange={typePerson("name")}
              />
              <TextField
                label={t("setup.instructed.firm")}
                name="instructing_firm"
                {...hint(fromLetter("instructing_party_firm", person.firm, (v) => v))}
                {...bad("instructing.firm")}
                value={person.firm}
                onChange={typePerson("firm")}
              />
              <TextField
                label={sw("details.their_email")}
                name="instructing_email"
                type="email"
                {...bad("instructing.email")}
                value={person.email}
                onChange={typePerson("email")}
              />
            </div>
          ) : (
            <div>
              <Button variant="quiet" onClick={() => setAdding(true)}>
                {t("setup.instructed.add_another")}
              </Button>
            </div>
          )}
        </Section>
        <Section id="setup-other-side" title={sw("details.other_side")}>
          {otherSide.length > 0 && (
            <ul className="av-rows av-setup-plain">
              {otherSide.map((p) => (
                <li key={p.id} className="av-row-item">
                  <span>{p.name}</span>
                </li>
              ))}
            </ul>
          )}
          <div className="av-stack">
            {others.map((name, i) => (
              <TextField
                key={i}
                label={
                  i === 0
                    ? String(vocabulary.other_side_prompt ?? "")
                    : t("setup.new_case.row_n", { label: String(vocabulary.other_side_prompt ?? ""), n: i + 1 })
                }
                {...hint(
                  allSuggested("other_side_name").includes(name)
                    ? sw("details.from_letter")
                    : i === 0 && vocabulary.other_side_example
                      ? String(vocabulary.other_side_example)
                      : undefined,
                )}
                {...(i === 0 ? bad("party.name") : {})}
                name={`against_${i}`}
                value={name}
                onChange={(e) => {
                  touched.current.add("others");
                  setOthers(others.map((v, j) => (j === i ? e.target.value : v)));
                }}
              />
            ))}
            <div>
              <LinkAction onClick={() => setOthers([...others, ""])}>
                {String(vocabulary.other_side_add_another ?? t("setup.new_case.add_another"))}
              </LinkAction>
            </div>
          </div>
        </Section>
        <SubjectIdentity
          subject={subject.data}
          locale={locale}
          value={identity}
          notes={{
            name: fromLetter("subject_name", identity.name, (v) => v),
            born: fromLetter("subject_date_of_birth", identity.born === letterBorn ? (born ?? "") : identity.born, () => letterBorn),
          }}
          onChange={(v) => {
            touched.current.add("identity");
            setIdentity(v);
            setIdentitySaved((s) => (s ? { ...s, fresh: false } : s));
          }}
          saved={identitySaved}
          errors={{ name: errors["identity.name"], born: errors["identity.date_of_birth"] }}
        >
          {statuses.length > 0 && (
            <Choice
              legend={t("setup.new_case.subject_is")}
              {...hint(vocabulary.subject_status_hint ? String(vocabulary.subject_status_hint) : undefined)}
              name="subject_status"
              segmented
              value={form.subject_status}
              onChange={(v) => set("subject_status", v)}
              options={statuses.map(([value, word]) => ({ value, label: humanise(word) }))}
            />
          )}
        </SubjectIdentity>
        <Section id="setup-oral" title={t("setup.oral.title")} intro={t("setup.oral.intro")}>
          <DictationBox
            caseId={caseId}
            context="oral_instructions"
            label={t("setup.oral.text")}
            value={oral.text}
            onChange={(text) => setOral((o) => ({ ...o, text }))}
            rows={4}
          />
          {errors["oral.text"] && <p className="av-field__error">{errors["oral.text"]}</p>}
          <TextField
            label={t("setup.oral.date")}
            name="received_on"
            type="date"
            {...bad("oral.received_on")}
            value={oral.on}
            onChange={(e) => setOral((o) => ({ ...o, on: e.target.value }))}
          />
        </Section>
        {message && !(message.tone === "error" && fixed) && (
          <Notice tone={message.tone}>
            <p>{message.text}</p>
          </Notice>
        )}
        <div className="av-row av-setup-actions">
          <Button type="submit" busy={sending.busy}>
            {t("setup.details.save")}
          </Button>
          <LinkButton variant="secondary" arrow to={`/cases/${caseId}/conflicts`}>
            {t("setup.details.next")}
          </LinkButton>
        </div>
      </form>
      </div>
      {stale && (
        <StaleChoice
          draft={form}
          saved={formOf(stale.data)}
          onKeepMine={() => sending.run(() => send(stale.etag))}
          onUseSaved={() => {
            setSaved(stale);
            setForm(formOf(stale.data));
            setStale(null);
          }}
          onClose={() => setStale(null)}
          show={(f) => f.label}
        />
      )}
    </div>
  );
}

function Letter({ caseId }: { caseId: string }) {
  // "Got a further letter?" on the questions screen lands here, not at the top of the page.
  const at = (useLocation().state as { at?: string } | null)?.at;
  useEffect(() => {
    if (at === "setup-letter") document.getElementById("setup-letter")?.scrollIntoView?.();
  }, [at]);
  const path = { params: { path: { case_id: caseId } } };
  const found = useResource(
    () => unwrap(api.GET("/v1/cases/{case_id}/instructions", { params: { ...path.params, query: { letters_only: true } } })),
    [caseId],
  );
  const [reading, setReading] = useState(false);
  const upload = useUpload();
  const [error, setError] = useState<string | null>(null);
  const letters = found.data ?? [];

  const add = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setError(null);
    upload.begin();
    try {
      const document_id = await uploadFile(caseId, file, "instructions", upload.options());
      await addLetter(caseId, document_id, letters.length > 0);
      setReading(true);
      found.reload();
    } catch (err) {
      if (!upload.stopped()) setError(errorMessage(err, { invalid: "setup.letter.invalid" }));
    }
  };

  return (
    <Section
      id="setup-letter"
      title={t("setup.letter.title")}
      intro={t("setup.letter.intro")}
    >
      {letters.length > 0 && (
        <ul className="av-rows av-setup-plain">
          {letters.map((l) => (
            <li key={l.id} className="av-row-item">
              <span>
                {t(
                  l.kind === "letter"
                    ? "setup.letter.first"
                    : "setup.letter.further",
                  { number: l.version_no },
                )}
              </span>
            </li>
          ))}
        </ul>
      )}
      <FileButton
        label={
          letters.length > 0
            ? t("setup.letter.add_further")
            : t("setup.letter.add")
        }
        accept="application/pdf,.pdf,.docx"
        onChange={(e) => void add(e)}
      />
      <UploadStatus upload={upload} />
      {reading && (
        <Notice>
          <p>{t("setup.letter.reading")}</p>
        </Notice>
      )}
      {error && (
        <Notice tone="error">
          <p>{error}</p>
        </Notice>
      )}
    </Section>
  );
}

function SamePerson({
  caseId,
  jurisdiction,
  identifierName,
}: {
  caseId: string;
  jurisdiction: string;
  identifierName?: string;
}) {
  const [identifier, setIdentifier] = useState("");
  const [result, setResult] = useState<Schemas["DuplicateCheck"] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const checking = useBusy();
  const check = async () => {
    setError(null);
    try {
      const value = identifier.trim();
      // once this case's own key is saved, leave this case out of the matches
      const body = saved
        ? { identifier: value, jurisdiction, case_id: caseId }
        : { identifier: value, jurisdiction };
      setResult(await unwrap(api.POST("/v1/cases/duplicate-check", { body })));
      await unwrap(
        api.PUT("/v1/cases/{case_id}/subject-key", {
          params: { path: { case_id: caseId } },
          body: { identifier: value },
        }),
      );
      setSaved(true);
    } catch (err) {
      setError(errorMessage(err, { invalid: "setup.same_person.invalid" }));
    }
  };
  const box = useRef<HTMLFormElement>(null);
  const [empty, setEmpty] = useState(false);
  return (
    <Section
      id="setup-same-person"
      title={t("setup.same_person.title")}
      intro={t("setup.same_person.intro")}
    >
      <form
        ref={box}
        className="av-stack"
        noValidate
        onSubmit={(e) => {
          e.preventDefault();
          if (!identifier.trim()) {
            setEmpty(true);
            box.current?.querySelector("input")?.focus();
            return;
          }
          void checking.run(check);
        }}
      >
        <TextField
          label={identifierName ? t("setup.same_person.identifier_named", { identifier: identifierName }) : t("setup.same_person.identifier")}
          name="identifier"
          autoComplete="off"
          {...(empty ? { error: sw("same_person.need_identifier") } : {})}
          value={identifier}
          onChange={(e) => {
            setEmpty(false);
            setIdentifier(e.target.value);
          }}
        />
        <div>
          <Button type="submit" variant="secondary" busy={checking.busy}>
            {t("setup.same_person.check")}
          </Button>
        </div>
      </form>
      {result && (
        <Notice tone={result.matches.length ? "warning" : "success"}>
          <p>
            {result.matches.length
              ? t("setup.same_person.found", {
                  label: result.matches.map((m) => m.label).join(", "),
                })
              : t("setup.same_person.none")}
          </p>
        </Notice>
      )}
      {error && (
        <Notice tone="error">
          <p>{error}</p>
        </Notice>
      )}
    </Section>
  );
}
