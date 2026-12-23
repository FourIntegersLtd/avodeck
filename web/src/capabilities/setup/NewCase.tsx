// S04 New case: the files and a short private name (decision 0043). Everything else is filled in on the case
// details screen (CaseDetails.tsx). The case is made the first time something needs it.
import { useRef, useState, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { t } from "../../foundation/i18n";
import { errorMessage } from "../../foundation/lib/errors";
import { useSession } from "../../foundation/lib/session";
import { useResource } from "../../foundation/lib/useResource";
import { UploadStatus } from "../../foundation/lib/UploadControls";
import { useUpload } from "../../foundation/lib/useUpload";
import { api, ApiError, ifMatch, unwrap, type Schemas } from "../../foundation/platform-client";
import { Button, DropZone, FocusedHeader, LoadError, Loading, Notice, TextField, Updating } from "../../foundation/ui";
import { addLetter, Choice, LinkAction, uploadFiles, uploadSummary, withEtag } from "./shared";
import { sw } from "./words";

/** One numbered part of the page: its own card, a header row and a line, then the fields. */
function Group({ number, title, intro, children }: { number: number; title: string; intro?: string; children: ReactNode }) {
  const id = `setup-part-${number}`;
  return (
    <section aria-labelledby={id} className="av-card av-setup-block">
      <div className="av-setup-block__head">
        <span className="av-setup-block__number" aria-hidden="true">
          {number}
        </span>
        <div className="av-setup-block__heading">
          <h2 id={id}>{title}</h2>
          {intro && <p className="av-muted">{intro}</p>}
        </div>
      </div>
      <div className="av-setup-block__body">{children}</div>
    </section>
  );
}

export function NewCase() {
  const found = useResource(async () => {
    const packs = await unwrap(api.GET("/v1/packs"));
    const codes = [...new Set(packs.map((p) => p.jurisdiction.code))];
    const jurisdictions = await Promise.all(
      codes.map((code) =>
        unwrap(
          api.GET("/v1/jurisdictions/{code}", { params: { path: { code } } }),
        ),
      ),
    );
    return { packs, jurisdictions };
  }, []);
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
  return <NewCaseForm {...found.data} />;
}

const ICONS = {
  letter: (
    <svg
      width="28"
      height="28"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.9"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      <rect x="3" y="5" width="18" height="14" rx="2" />
      <path d="M3 7l9 6 9-6" />
    </svg>
  ),
  records: (
    <svg
      width="28"
      height="28"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.9"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      <path d="M7 3h8l4 4v13H7z" />
      <path d="M4 6v15h12" />
    </svg>
  ),
  other: (
    <svg
      width="28"
      height="28"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.9"
      strokeLinecap="round"
      aria-hidden="true"
      focusable="false"
    >
      <path d="M12 5v14M5 12h14" />
    </svg>
  ),
};

/** The words of a vocabulary map (key -> word), in the pack's order. */
const wordsOf = (map: unknown): Record<string, string> =>
  map && typeof map === "object" ? (map as Record<string, string>) : {};

type Kind = "letter" | "records" | "other";
interface AddedFile {
  id: string;
  name: string;
}
type Pages = Record<string, number | null>;

const pagesText = (n: number) => t("setup.new_case.pages", { count: n, n: n.toLocaleString() });

/** "6 files · 1,268 pages" when every file's pages are known, else just "6 files". */
function filesLine(ids: string[], pages: Pages): string {
  const files = t("setup.new_case.files_count", { count: ids.length });
  const counts = ids.map((id) => pages[id]);
  if (counts.some((n) => n == null)) return files;
  return t("setup.new_case.files_pages", { files, pages: pagesText(counts.reduce<number>((sum, n) => sum + (n ?? 0), 0)) });
}

function AddedFiles({ files, pages, busy, onRemove }: { files: AddedFile[]; pages?: Pages; busy: boolean; onRemove: (file: AddedFile) => void }) {
  return (
    <ul className="av-setup-plain av-setup-added">
      {files.map((f) => (
        <li key={f.id}>
          <span>{f.name}</span>
          {pages?.[f.id] != null && <span className="av-muted">{pagesText(pages[f.id]!)}</span>}
          <LinkAction disabled={busy} onClick={() => onRemove(f)}>
            {sw("new_case.remove_file", { name: f.name })}
          </LinkAction>
        </li>
      ))}
    </ul>
  );
}

function NewCaseForm({ packs, jurisdictions }: { packs: Schemas["PackCombination"][]; jurisdictions: Schemas["JurisdictionSummary"][] }) {
  const { me } = useSession();
  const navigate = useNavigate();
  const memberships = me?.memberships ?? [];
  const personal = memberships.find((m) => m.kind === "personal") ?? memberships[0];
  const [organisation, setOrganisation] = useState(personal?.organisation_id ?? "");
  const team = memberships.find((m) => m.organisation_id === organisation && m.kind !== "personal");
  const required = useResource(
    async () =>
      team ? unwrap(api.GET("/v1/new-case/template", { params: { query: { organisation_id: team.organisation_id } } })) : null,
    [team?.organisation_id],
  );
  const checkingTemplate = required.loading && required.data !== undefined;
  const [combo, setCombo] = useState(0);
  const [label, setLabel] = useState("");
  const [added, setAdded] = useState<Record<Kind, AddedFile[]>>({ letter: [], records: [], other: [] });
  const [sending, setSending] = useState<{ kind: Kind; name: string } | null>(null);
  const [pages, setPages] = useState<Pages>({});
  const [missing, setMissing] = useState<{ label?: boolean; records?: boolean }>({});
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const upload = useUpload();
  const [percent, setPercent] = useState(0);
  /** The upload's options, also keeping how much of the file has gone. */
  const options = () => {
    const given = upload.options();
    return {
      ...given,
      onProgress: (progress: Parameters<NonNullable<typeof given.onProgress>>[0]) => {
        setPercent(Math.round(progress.fraction * 100));
        given.onProgress?.(progress);
      },
    };
  };
  const made = useRef<{ id: string; label: string } | null>(null);
  const etag = useRef("");
  const pack = packs[combo];
  const place = jurisdictions.find((j) => j.code === pack?.jurisdiction.code);
  const sender = Object.values(wordsOf(place?.vocabulary.instructing_party_types))[0] ?? "";
  const name = () => label.trim() || t("setup.new_case.untitled");

  /** The case, made the first time something needs it. */
  const ensureCase = async (): Promise<string> => {
    if (made.current) return made.current.id;
    if (!pack) throw new Error("no pack");
    const first = name();
    const created = await withEtag(
      api.POST("/v1/cases", {
        body: {
          organisation_id: organisation,
          jurisdiction: pack.jurisdiction.code,
          case_type: pack.case_type.code,
          specialty: pack.specialty.code,
          label: first,
        },
      }),
    );
    etag.current = created.etag;
    made.current = { id: created.data.id, label: first };
    return created.data.id;
  };
  const rename = async (id: string, label: string) => {
    const next = await withEtag(
      api.PATCH("/v1/cases/{case_id}", { params: { path: { case_id: id } }, body: { label }, headers: ifMatch(etag.current) }),
    );
    etag.current = next.etag;
    made.current = { id, label };
  };
  /** The case with the name as it is typed now. */
  const saveName = async (): Promise<string> => {
    const id = await ensureCase();
    if (made.current && made.current.label !== name()) {
      try {
        await rename(id, name());
      } catch (err) {
        if (!(err instanceof ApiError && err.code === "stale")) throw err;
        // Preparing the files moves the case on by itself: read it again and save the name once more.
        etag.current = (await withEtag(api.GET("/v1/cases/{case_id}", { params: { path: { case_id: id } } }))).etag;
        await rename(id, name());
      }
    }
    return id;
  };
  const guard = async (work: () => Promise<void>) => {
    setError(null);
    setBusy(true);
    try {
      await work();
    } catch (err) {
      setError(errorMessage(err, { invalid: "setup.new_case.invalid", forbidden: "setup.new_case.forbidden" }));
    } finally {
      setBusy(false);
    }
  };

  const drop = (kind: Kind) => (files: File[]) =>
    void guard(async () => {
      const id = await ensureCase();
      upload.begin();
      let letters = added.letter.length;
      const out = await uploadFiles(
        id,
        files,
        kind === "letter" ? "instructions" : kind,
        async (file, document_id) => {
          if (kind === "letter") {
            await addLetter(id, document_id, letters > 0);
            letters += 1;
          }
          setAdded((a) => ({ ...a, [kind]: [...a[kind], { id: document_id, name: file.name }] }));
          if (kind === "records") setMissing((m) => ({ ...m, records: false }));
        },
        options(),
        (file) => {
          setPercent(0);
          setSending({ kind, name: file.name });
        },
      );
      setSending(null);
      const summary = uploadSummary(out);
      if (summary && !upload.stopped()) setError(summary);
      await countPages(id);
    });
  const remove = (kind: Kind) => (file: AddedFile) =>
    void guard(async () => {
      const id = await ensureCase();
      await unwrap(
        api.DELETE("/v1/cases/{case_id}/documents/{document_id}", { params: { path: { case_id: id, document_id: file.id } } }),
      );
      setAdded((a) => ({ ...a, [kind]: a[kind].filter((f) => f.id !== file.id) }));
    });
  /** The page counts of the files dropped so far (read from each PDF's page tree; a failure just shows no count). */
  const countPages = async (id: string) => {
    try {
      const files = await unwrap(api.GET("/v1/cases/{case_id}/files", { params: { path: { case_id: id } } }));
      setPages(Object.fromEntries(files.map((f) => [f.document_id, f.page_count])));
    } catch {
      /* the counts are a nicety; the files are safe */
    }
  };
  const prepare = () => {
    const gaps = { label: !label.trim(), records: added.records.length === 0 };
    setMissing(gaps);
    if (gaps.label) document.querySelector<HTMLInputElement>('input[name="label"]')?.focus();
    if (gaps.label || gaps.records) return;
    void guard(async () => {
      const id = await saveName();
      await unwrap(api.POST("/v1/cases/{case_id}/process", { params: { path: { case_id: id } } }));
      navigate(`/cases/${id}/details`);
    });
  };
  const later = () => {
    // Nothing to keep yet: say so rather than make an empty case.
    if (!label.trim() && !Object.values(added).some((files) => files.length)) {
      setError(sw("new_case.need_name_or_file"));
      return;
    }
    void guard(async () => {
      await saveName();
      navigate("/");
    });
  };

  /** What one box shows under its words: the file being sent, what is in, and what is missing. */
  const inside = (kind: Kind) => (
    <>
      {kind === "records" && added.records.length > 0 && <p>{filesLine(added.records.map((f) => f.id), pages)}</p>}
      {added[kind].length > 0 && (
        <AddedFiles files={added[kind]} {...(kind === "letter" ? { pages } : {})} busy={busy} onRemove={remove(kind)} />
      )}
      {sending?.kind === kind && upload.running && (
        <>
          <p>{sending.name}</p>
          {percent > 0 && percent < 100 && <p>{sw("new_case.percent", { percent })}</p>}
          <UploadStatus upload={upload} stopLabel={sw("new_case.stop_file", { name: sending.name })} />
        </>
      )}
      {kind === "letter" && added.letter.length > 0 && <p role="status">{sw("questions.warning.needs_name")}</p>}
      {kind === "records" && missing.records && (
        <p className="av-field__error" role="alert">
          {sw("new_case.need_records")}
        </p>
      )}
    </>
  );

  return (
    <>
      <FocusedHeader title={t("setup.new_case.bar")} cancelTo="/" cancelLabel={t("setup.cancel")} />
      <div className="av-page av-setup-page av-stack">
        <div className="av-row av-row--spread av-setup-title">
          <div>
            <h1>{t("setup.new_case.title")}</h1>
            <p className="av-muted av-setup-lead">{sw("new_case.needed")}</p>
          </div>
        </div>
        <Group number={1} title={t("setup.new_case.group_case")}>
          {memberships.length > 1 && (
            <Choice
              legend={t("setup.new_case.who_for")}
              hint={t("setup.new_case.who_for_hint")}
              name="organisation"
              value={organisation}
              onChange={setOrganisation}
              options={memberships.map((m) => ({
                value: m.organisation_id,
                label: m.kind === "personal" ? t("setup.new_case.own_practice") : m.name,
              }))}
            />
          )}
          {checkingTemplate && <Updating label={sw("new_case.checking_template")} />}
          {team && !checkingTemplate && required.data?.locked && (
            <p className="av-hint" role="note">
              {sw("new_case.template_locked", { name: team.name })}
            </p>
          )}
          {packs.length > 1 && (
            <Choice
              legend={t("setup.new_case.kind")}
              name="combination"
              value={String(combo)}
              onChange={(v) => setCombo(Number(v))}
              options={packs.map((p, i) => ({
                value: String(i),
                label: t("setup.new_case.kind_option", { case_type: p.case_type.name, specialty: p.specialty.name }),
              }))}
            />
          )}
          <TextField
            label={t("setup.case.label")}
            hint={t("setup.case.label_hint")}
            name="label"
            maxLength={200}
            {...(missing.label ? { error: sw("new_case.need_name") } : {})}
            value={label}
            onChange={(e) => {
              setLabel(e.target.value);
              setMissing((m) => ({ ...m, label: false }));
            }}
          />
        </Group>
        <Group number={2} title={t("setup.new_case.files")} intro={t("setup.new_case.intro", { sender })}>
          <div className="av-setup-drops">
            <div className="av-setup-drop">
              <DropZone
                title={t("setup.new_case.letter")}
                icon={ICONS.letter}
                added={added.letter.length > 0}
                accept="application/pdf,.pdf,.docx"
                disabled={busy}
                onFiles={drop("letter")}
              >
                {inside("letter")}
              </DropZone>
            </div>
            <div className="av-setup-drop">
              <DropZone
                title={t("setup.new_case.records")}
                hint={t("setup.new_case.records_hint")}
                icon={ICONS.records}
                added={added.records.length > 0}
                multiple
                disabled={busy}
                onFiles={drop("records")}
              >
                {inside("records")}
              </DropZone>
            </div>
            <div className="av-setup-drop">
              <DropZone
                title={t("setup.new_case.other")}
                hint={t("setup.new_case.other_hint")}
                icon={ICONS.other}
                added={added.other.length > 0}
                multiple
                disabled={busy}
                onFiles={drop("other")}
              >
                {inside("other")}
              </DropZone>
            </div>
          </div>
        </Group>
        {error && (
          <Notice tone="error">
            <p>{error}</p>
          </Notice>
        )}
        {(missing.label || missing.records) && (
          <p className="av-field__error" role="alert">
            {t("errors.check_fields")}
          </p>
        )}
        <div className="av-row av-row--spread av-setup-footer">
          <Button variant="quiet" disabled={busy} onClick={later}>
            {t("setup.new_case.later")}
          </Button>
          <Button arrow disabled={busy} onClick={prepare}>
            {t("setup.new_case.prepare")}
          </Button>
        </div>
      </div>
    </>
  );
}
