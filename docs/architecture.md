# Avodeck architecture

**Who this is for:** anyone (or any Claude Code session) building Avodeck. It holds only what you need to build: the rules, the system shape, the engine and packs, the data model, the API, the AI tasks, the pipeline and the build plan, in that order.

**Not in here:** research evidence, vendor comparisons, costs, compliance analysis and market notes. Those live in `docs/research/background.md`. You do not need them to build; read them only when making a vendor, cost, legal or market decision.

**Also read:** the root `AGENTS.md` (rules and how we work), your slice brief in `docs/slices/`, and `docs/decisions/` before changing anything structural.

---

## 1. What we're building and the rules that never bend

Avodeck is a records-review engine for expert witnesses. A bundle of records goes in; every page is numbered and read by the computer; facts are pulled out, each tied to the exact words on its page; the records are sorted against the issues in the instruction letter (nothing is hidden), the expert reads what matters to those issues and checks each fact when they cite it (decision 0039, planned behind the flags `focus_filter` and `verify_at_cite`; until then the expert reads every page and checks every suggestion), arranges the facts on a timeline and against their questions, and writes their own conclusions with page references; a compliant report comes out with a full audit trail. It then supports the court stage (written questions, expert meetings, re-paginated court bundles, the witness box).

**Launch configuration:** England and Wales · clinical negligence, breach of duty · general practice. Everything else (other specialties, causation and prognosis, personal injury, other countries) is added later as packs, not rewrites (section 3).

**The non-negotiables** (full wording and tests in the root `AGENTS.md`):
1. The AI never writes opinion.
2. Every fact cites OCR word IDs on a numbered page; the server rejects anything else; only facts the expert has verified or edited, on pages the named expert has read, can be cited.
3. Blind read is enforced by the server (for the named expert and any role in the pack's `blind_read_duties`, facts return 423 until they have read the page's current picture).
4. The browser talks only to FastAPI.
5. Data stays in the home region (UK cell at launch); the UK cell's compute runs on Railway, Amsterdam (ADR 0021). One temporary exception, for synthetic data only: ADR 0036.
6. No patient text in logs.
7. Identifiers are stripped from text, and painted out of page pictures, before every AI call.
8. Served reports are locked; changes go through a supplementary report.
9. Access is checked on every case route (`require_case_access(action)`: who may do what is in `docs/spec/permissions.md`).
10. Step-up (recent MFA) for sign, send, export, delete and retention.
11. No country, case type or specialty is hard-coded; everything that varies comes from packs; every UI string uses an i18n key.

---

## 2. System shape

### 2.1 Stack (UK cell)

| Part | Service | Region | Patient data? |
|---|---|---|---|
| Frontend | React + TypeScript on Vercel; renders screens only | Global CDN | No |
| API | FastAPI on Railway (no servers to manage; ADR 0021) | Amsterdam, no data at rest | Yes |
| Worker | Same codebase, App Platform worker component; Postgres job queue | London | Yes |
| Scheduled jobs | App Platform scheduled component (deadlines, deletion) | London | Yes |
| Database, auth | Supabase: Postgres + pgvector, Auth (called only by FastAPI) | London | Yes |
| Case files | AWS S3, private bucket, SSE-S3 + per-case envelope encryption (ADR 0032) | London (eu-west-2) | Yes |
| LLM | Claude Sonnet 5 / Opus 5.5 via AWS Bedrock, in-region model IDs only | London | Yes, identifiers stripped |
| OCR | Azure AI Document Intelligence (Layout, Read) | UK South | Yes |
| Dictation | Azure Speech (language and phrase list from the case's packs; en-GB at launch), relayed through FastAPI over WebSocket | UK South | Yes |
| Email | Resend | Outside UK | No (patient-free content only) |
| Errors / billing / analytics | Sentry EU (scrubbed) · Stripe · PostHog EU cookieless | — | No |

### 2.2 How a request flows

- **Browser → FastAPI only.** Login, uploads (8 MB chunks), page images, downloads, dictation (WebSocket) and progress (server-sent events) all go through FastAPI. No Supabase, Azure or AWS keys or URLs in the frontend. Exceptions: the signature pad and the offline witness-box search.
- **FastAPI → Postgres** as restricted roles (`app_api`, `app_worker`), never the service role. Each request or job sets who is acting (`SET LOCAL app.person_id` / `app.job_case_id`), so row-level security really repeats the access check (ADR 0013). Tables live in a schema not exposed to Supabase's Data API. The service-role key is used only for Supabase Auth admin calls (Storage moved to S3, ADR 0032).
- **Long work** (OCR, extraction, report building, matching, export, deletion) is queued; the API returns `202` + `job_id`; the worker processes it page by page, idempotently.
- **AI calls** go only through the AI kit (`api/app/core/ai/`), which strips identifiers, enforces the cell's model allow-list, validates structured output, checks provenance and logs metadata (never content).

### 2.3 Regional cells

Each region is a complete, identical deployment with its own data. Nothing patient-related is shared between regions.

| Cell | App + worker | Database, auth, files | Claude | OCR + speech | Status |
|---|---|---|---|---|---|
| **uk** | Railway, Amsterdam (ADR 0021) | Supabase, London | Bedrock, London in-region | Azure UK South | Launch |
| **au** | Host chosen when the cell is built (ADR 0021), Sydney | Supabase, Sydney | Bedrock, Sydney (check in-region models) | Azure Australia East | Later |
| **ca** | Host chosen when the cell is built (ADR 0021), Toronto | Supabase, Canada | Bedrock, Canada (check models) | Azure Canada Central | Later |
| **nz** | Served from the **au** cell if NZ customers and law accept it; AWS and Azure have NZ regions but Supabase does not | — | — | — | Decide later |

- **One codebase, configured per cell:** `REGION=uk|au|ca`. The cell's config supplies Supabase project, storage bucket, Bedrock model IDs and region, Azure endpoints, Resend domain, Stripe account settings, and the list of packs allowed in that cell.
- **Region-locked:** the AI kit refuses any model ID or endpoint not in the cell's allow-list (generalises the UK-only rule).
- **Addresses:** experts use `uk.avodeck.com`, `au.avodeck.com`; the API is `{region}.api.avodeck.com`.
- **Tiny global layer:** marketing site plus a directory of `email → region` for sign-in routing. No patient data, no case data.
- **No cross-region moves of case data.** An expert who works in two countries has an account in each cell.

---

## 3. The engine and packs

### 3.1 Engine building blocks (never specific to a country, case type or specialty)

| Block | What it is |
|---|---|
| Bundle, document, page | Uploaded files split into pages with permanent numbers; appended records continue the numbering |
| OCR words | Every word on every page with its position and confidence |
| Fact | A typed item pulled from a page (kind from the fact-kind registry), with word IDs, bounding box, dates and status (suggested / verified / rejected / edited) |
| Verification and page-read logs | Append-only, hash-chained records of what the expert checked and read |
| Timeline | Facts arranged by date in lanes (lanes come from the specialty pack) |
| Availability | When each item became visible to the clinician, computed by code, for "As the clinician saw it" |
| Questions | The instructing party's questions, typed by the case-type pack |
| Findings | Results of "Things to look at" rules (rules defined as data in packs) |
| Workspace and citations | The expert's own text, with citation objects pointing at verified facts |
| Report | Assembled from the case-type pack's sections into the expert's own Word template; locked and hashed when served |
| Deadlines and meetings | Generated from pack rules; court directions override |

### 3.2 Pack layers

Every case carries three codes (jurisdiction, case type, specialty). The loader merges **four** layers, in this order; later layers add to or override earlier ones:

1. **Jurisdiction** (the country or legal system)
2. **Case type** (the kind of work)
3. **Specialty** (the expert's field, written without any country in it)
4. **Overlay**: jurisdiction × specialty (the things that depend on both, such as the record systems used, the guidance bodies, the local title for the clinician, drug monitoring tables and dictation phrase lists). Optional; most combinations need only a few files.

| Layer | Launch pack | Holds | Later examples |
|---|---|---|---|
| **Jurisdiction** | `gb-eaw` (England and Wales) | Court rules, declarations and statement-of-truth wording, deadlines, meeting types, legal tests, date order, identifier formats, retention, vocabulary (claimant, solicitor, trial bundle) | `gb-sct`, `au-nsw`, `ca-on` |
| **Case type** | `clin-neg-breach` | Workflow steps and which screens appear, question types, report sections and compliance checklist, final checks | `clin-neg-causation`, `pi-condition-prognosis`, NHS incident review |
| **Specialty** | `general-practice` | Profession, fact kinds and their fields, source types, timeline lanes, "Things to look at" checks (rules as data), specialty final checks, neutral vocabulary ("general practitioner") | `emergency-medicine`, `orthopaedics`, `obstetrics`, `dental`, `physiotherapy` |
| **Overlay** | `gb-eaw/general-practice` | Record systems and their cues (EMIS, SystmOne), guideline sources and licences (NICE), local clinician title ("GP"), drug-monitoring table, dictation phrase list, local source-type names | `au-nsw/general-practice` (Best Practice, MedicalDirector; RACGP; "GP"), `ca-on/general-practice` ("family physician") |

```
packs/
  jurisdiction/gb-eaw/      pack.yaml, vocabulary.yaml, declarations.md, deadlines.yaml, holidays.yaml, meetings.yaml,
                            legal_tests.md, report.yaml (court compliance items), final_checks.yaml, identifiers.py
  case-type/clin-neg-breach/ workflow.yaml (steps, screens, and the `meters` each step counts), questions.yaml, report_sections.yaml (section and appendix keys with their headings), final_checks.yaml, opinion.yaml (point-side, opinion-view, loaded-word and range-note wording)
  specialty/general-practice/ pack.yaml (profession), facts.yaml, sources.yaml, lanes.yaml, checks.yaml, final_checks.yaml, vocabulary.yaml,
                            extraction.yaml (identity and mandatory fields, span shapes, risk list, sweep words, context cues; 0049)
  overlay/gb-eaw/general-practice/ records.yaml, guidelines.yaml, vocabulary.yaml, speech_phrases.yaml, drug_monitoring.yaml,
                            focus_codes.yaml (code systems, codes and dated guidance for the focused review),
                            extraction.yaml (local words added to the specialty's)
  _fixtures/                 deliberately strange test packs (see 3.6); never allowed in a real cell
```

- **One loader:** `api/app/core/packs.py` validates every pack against a JSON Schema (`packs/schema/`) and refuses incomplete ones.
- **Inheritance:** a pack may declare `extends: <code>` in its layer (e.g. `ime-au-nsw-workers-comp` extends `ime`; `gb-sct` could extend a shared `gb-common`). Child files override parent files key by key.
- **Merge rules:** dictionaries merge by key, later layer wins; lists that are registries (fact kinds, lanes, checks, sections, final checks) are unioned by `key`, and a later layer can disable an entry with `enabled: false`; text files (declarations, legal tests) are replaced whole. A key defined twice in the same layer is an error.
- **Placeholders, not words:** pack text that needs another layer's word uses placeholders, e.g. `{clinician}`, `{clinicians}`, `{instructing_party}`, `{subject}`, filled at merge time. A jurisdiction file must never contain a specialty word, and a specialty file never a country's word (pack lint in CI).
- **Versioned:** each pack has a version; a served report stores the versions it was built with.
- **Tested per combination:** synthetic bundles and the nightly evaluation run per jurisdiction × case type × specialty in `evals/`.
- **Guardrail against sprawl:** a new pack must reuse at least 70% of existing screens; if not, it's a product decision, not a pack.

### 3.3 Registries and workflow

- **Registries the packs extend:** fact kinds (with field schemas), record source types, question types, party roles, instructing-party types, expert roles, document kinds, deadline kinds, timeline lanes, "Things to look at" checks, report sections, final checks, meeting types, court tracks, written-question classifications. Code never uses fixed lists for these.
- **Rule types in code, rule instances in packs:** the checks engine implements a small set of generic rule types once (no_action_within, not_acknowledged_within, monitoring_overdue, not_reached_clinician, actions_not_done, field_missing, not_followed_up). Packs only choose and parameterise them, so a new specialty adds checks without new code. A genuinely new rule type is an engine change with its own tests.
- **Lanes, sources and kinds carry their meaning:** a lane lists its fact `kinds` and may add `when: {field: value}`; a fact goes to the first lane whose kinds include its kind and whose `when` matches, else to the first lane listing its kind with no `when`. Lane labels and the "As the clinician saw it" title are vocabulary (`lanes`, `as_seen_title`). A source type may be `own_record` (the clinician's own record) and a fact kind may `arrive` from outside (results, letters: never available on their own event date). Each check row carries its rule's parameters (`checks.schema.json`). The overlay's `guidelines.yaml` lists guideline `versions` in force (labels, dates and links only, decision 0005).
- **Expertise boundaries:** the specialty pack lists question types usually outside its expertise (general practice: causation); the case-type pack never names a specialty.
- **Workflow from the case type:** the case header's steps and the screens inside each step come from `workflow.yaml`. Breach shows "As the clinician saw it" and "Points against"; a later condition-and-prognosis pack adds "Examination" and "Injuries and prognosis" and hides "As the clinician saw it".

### 3.4 Neutral naming

- **i18n from day one:** every interface string uses a translation key; en-GB is the base with small overrides for en-AU, en-NZ and en-CA. The plain-language glossary becomes one file per locale. Dates, numbers and currency use the expert's locale.
- **Locale-aware dates:** the date normaliser takes the pack's default date order. It flags any ambiguous date (e.g. 03/04/24) as "Please check" instead of guessing. Two-digit years and dates on the line above are resolved by a fixed rule and flagged through `date_basis` (ADR 0017). The model only points at a date: it is stored when it is printed in the words the fact cites or above the fact, with those words as its own citation, and never from the model's writing of it.
- **Dictation language:** the pack sets the speech language (en-GB, en-AU, en-NZ, en-CA) and the phrase list (local drug names, abbreviations).
- **Identifier stripping:** recognisers come from the pack (NHS number now; Medicare, NHI and provincial health numbers later).
- **Registration:** an expert profile records the professional registration body (GMC now; AHPRA, CPSO, MCNZ later) instead of a GMC-only field.
- **Billing:** currency and tax per billing profile (person or organisation); Stripe Tax handles VAT/GST/HST.
- **Retention:** default retention period from the pack, not a hard-coded six years. Policies are `delete_now`, `keep_default` (years from the pack) and `return_then_delete`.
- **Time:** all timestamps stored in UTC. Each jurisdiction pack sets its `timezone` (or a list, for countries with several); each expert has a `timezone`. Deadlines are calculated in the court's timezone and shown in the expert's.
- **Court calendars:** deadline rules state `calendar_days` or `business_days`, and the jurisdiction pack names its public-holiday source (England and Wales: GOV.UK bank holidays), its `working_week`, and keeps a dated snapshot in `holidays.yaml`; a deadline outside the snapshot's range is refused. Never assume weekends or holidays in code.
- **Parties and instructing parties:** the case type declares party roles (e.g. `instructing_side`, `other_side`, `joint`) and instructing-party types (solicitor, insurer, coroner, scheme, regulator); the jurisdiction pack labels them (claimant, defendant, plaintiff). Code never says claimant or solicitor.
- **Professions:** the specialty pack declares the profession (doctor, nurse, physiotherapist, psychologist, dentist); the jurisdiction pack maps each profession to its registration bodies (GMC, NMC, HCPC; AHPRA). Experts can hold more than one specialty.
- **Court tracks and question rules:** optional jurisdiction registries (e.g. England and Wales tracks; how written questions are classified). A jurisdiction without them simply hides those fields.
- **Units and number formats:** values are stored exactly as printed; any unit conversion or normal ranges for display come from the overlay pack, never from code.
- **Language:** OCR, extraction prompts and dictation take their language from the packs, so a French-language jurisdiction (Quebec) is a pack plus i18n files, not a code change.
- **Compliance per country:** a privacy impact assessment, terms, processor agreement and sub-processor list for each cell.

**Renamed concepts:**

| UK-specific (old) | Neutral (new) |
|---|---|
| `p35_questions`, `/p35` | `written_questions`, `/written-questions` (rule_ref holds "CPR 35.6") |
| `joint_statements`, `/joint-statements` | `expert_meetings`, `/expert-meetings` (type: joint statement, joint report, conclave) |
| `trial_bundles`, `/trial-bundles` | `court_bundles`, `/court-bundles` |
| PD35 checklist | compliance checklist (PD35 for England and Wales) |
| `/statement-of-truth` | `/jurisdictions/{code}` (declarations come from the pack) |
| `gmc_number` | `registration_body` + `registration_number` |
| `hourly_rate_gbp` | `hourly_rate` + `currency` |
| `guideline_versions` (NICE only) | `guideline_versions` with `jurisdiction` and `source` |
| `solicitor_requests`, `/solicitor-requests`, `/solicitor-notes`, `tell-solicitor` | `instructing_party_requests`, `/instructing-party-requests`, `/instructing-party-notes`, `tell-instructing-party` |
| `cases.solicitor_name`, `cases.side` (claimant/defendant/joint), `cases.track` | `cases.instructing_party_name` + `instructing_party_type`, `cases.party_role` (pack key), `cases.court_track` (optional pack key) |
| `gp_actions_requested`, `sent_to_gp` | `actions_requested_of_clinician`, `sent_to_clinician` |
| `keep_6_years` | `keep_default` (years from the pack) |
| `experts.specialty` | `experts.specialties[]` + `profession` |

Screen names stay plain English for each locale (e.g. "Questions from the other side", "Trial page numbers"); only the words that differ come from the pack.

Also neutral: "clinician" (not GP) in code and logic; "subject" in code (the pack displays patient, claimant or deceased); "instructing party" (the pack displays solicitor).

### 3.5 How code uses packs

- **One entry point:** `pack = packs.for_case(case)` (in `api/app/core/packs.py`) returns the merged pack from all four layers (jurisdiction, case type, specialty, and the jurisdiction × specialty overlay), cached and version-stamped.
- **Examples:** `pack.deadline("written_questions", served_on)` (uses the pack's calendar and timezone), `pack.declarations()`, `pack.term("instructing_side")`, `pack.party_roles()`, `pack.instructing_party_types()`, `pack.registration_bodies(profession)`, `professional_titles` (a profession's greeting title, jurisdiction pack), `pack.timezone`, `pack.retention_years`, `pack.quarantine_purge_days`, `pack.instructing_party_request(**slots)`, `pack.speech()`, `pack.prompt_context()`, `pack.ai_screening()`, `pack.workflow_steps()`, `pack.question_types()`, `pack.fact_kinds()`, `pack.lanes()`, `pack.checks()`, `pack.own_record_sources()`, `pack.arriving_kinds()`, `pack.guidelines()`, `pack.guideline_sources()`, `pack.focus_topics()`, `pack.focus_topic_rules(topic)`, `pack.focus_rule_facts()`, `pack.focus_raise_reasons()`, `pack.focus_code_systems()`, `pack.focus_codes(on)`, `pack.focus_guidance(on)`, `pack.report_sections()`, `pack.compliance_checklist()` (with `page_limit` per court track), `pack.page_limits()`, `pack.document_kinds()`, `pack.outside_expertise_parts()`, `pack.subject_statuses()`, `pack.date_order`, `pack.identifier_recognisers()`, `pack.record_hints()`.
- **Never hard-code** in slice code, prompts, schemas, enums or tests outside fixtures: court or rule names (CPR, PD35, Part 35), guidance bodies (NICE), "statement of truth", party or instructing-party words (claimant, defendant, solicitor), clinician titles (GP), record systems (EMIS, SystmOne), identifier types (NHS number), currencies, date orders, timezones, holiday rules, retention periods or fixed lists of anything in a registry.
- **Recorded on the report:** `cases.pack_versions` and each served report store the pack versions used, so later wording changes never alter old reports.
- **Tested per combination:** `evals/<jurisdiction>/<case-type>/<specialty>/` holds synthetic bundles and expected facts.

### 3.6 Proving the engine is pack-driven

- **Fixture packs:** `packs/_fixtures/` holds a deliberately strange combination: `zz-test` (month-first dates, a different identifier format, 21-day deadlines in business days, a non-London timezone, "petitioner" and "counsel" instead of claimant and solicitor), `zz-case` (different workflow steps and question types) and `zz-specialty` (a non-doctor profession, different fact kinds and lanes).
- **Core test:** the foundation runs the core API flows and screen copy twice, with the launch packs and with the fixture packs. Any word or rule that comes out the same under both, when it should come from a pack, fails the build. This is the main guard for rule 11.
- **Pack lint (CI):** every pack validates against `packs/schema/`; jurisdiction files contain no specialty words; specialty files contain no country words; placeholders resolve; every registry key has an i18n label.
- **Slice code scan (CI):** the forbidden-word list in 3.5 is scanned in `api/app/features`, `web/src/capabilities` and prompt templates.

### 3.7 What each layer must provide

| Layer | Required | Optional |
|---|---|---|
| Jurisdiction | code, name, version, cell, locale, timezone, date_order, currency, holiday source, registration bodies by profession, retention years, quarantine purge days, vocabulary for party roles and instructing-party types and the instructing-party request wording, declarations, deadlines (with calendar rule), report compliance items, identifier recognisers | court tracks, written-question classifications, meeting types, legal tests, final checks |
| Case type | code, name, version, expert roles, party roles, instructing-party types, workflow steps and screens, question types, report sections | case-type declarations, final checks, extra registries, `ai_screening` (screening grades that must be read before sign-off, default `clear`; share of `clear` that brings a warning, default none) |
| Specialty | code, name, version, profession, fact kinds (with field schemas), source types, lanes | checks, final checks, vocabulary |
| Overlay | — | record systems and cues, guideline sources, local vocabulary (clinician title), speech phrases, drug monitoring, unit display rules, `ai_screening` (each key stated replaces the case type's) |

---

## 4. Data model (Supabase Postgres)

Grouped by area (4.1–4.11), in the order a case moves through them; the data dictionary uses the same groups. `id` is a UUID on every table; all case data carries `case_id` and is covered by row-level security. **In plain words** says what each table is for and how it links to others; every field is explained in plain English in `docs/spec/data-dictionary.md`. Behaviour (who can do what, lifecycles, leaving) is in section 10 and `docs/spec/behaviour-index.md`.

### 4.1 People

Who signs in, and the professional profile of those who give evidence.

| Table | In plain words | Key fields |
|---|---|---|
| `people` | One row per person who can sign in (an expert, an assistant, an agency admin). Their login lives in Supabase Auth; this is their Avodeck profile. | id (= auth user id), full_name, email, locale, timezone, home_region, records_custodian (name, email), focus_review_default (decision 0039: the person's own on/off default for focused review in the cases made from then on, false until they choose), created_at, closed_at, email_bounced_at |
| `experts` | The professional side of a person who gives expert evidence: profession, specialties and registration. Not every person is an expert (assistants are not). One per person. | person_id, profession, specialties[], registration_body, registration_number, hourly_rate, currency, default_retention, default_jurisdiction |
| `expert_roles` | The clinical jobs an expert has held and when (e.g. GP partner 2005–now). Used to check they practised in the relevant setting and period. | expert_id, specialty, role_title, setting, period |
| `expert_training` | Courses and qualifications listed on the expert's CV. | expert_id, title, year |
| `report_templates` | A Word file the expert's reports are built into. Can belong to a person or an organisation. | owner_type (person/organisation), owner_id, storage_path, sha256, style_map, heading_map, version |
| `declarations` | Any extra declaration wording the expert adds; the court's fixed wording comes from the pack. | expert_id, jurisdiction, kind, text, locked_at |
| `signatures` | The expert's signature image. | expert_id, storage_path, method, created_at |
| `sessions` | Each device a person is signed in on, so they can see and sign out devices. The cookie holds a random token; only its scrambled copy is kept, and Supabase Auth's tokens stay here, never in the browser. | person_id, token_hash, csrf_hash, device_label, aal, mfa_verified_at, created_at, last_seen_at, revoked_at, revoked_reason |
| `mfa_recovery_codes` | One-time backup codes for when someone loses their phone (stored scrambled). | person_id, code_hash, used_at |
| `password_change_attempts` | Wrong current passwords given to `POST /v1/auth/password/change` in the last 15 minutes (5 lock it for the rest of the window); reset on success. | person_id, failures, window_started_at, created_at |
| `mfa_attempts` | Wrong authenticator codes in the last 15 minutes (5 lock MFA for the rest of the window) and the last code accepted, so it cannot be used twice. | person_id, failures, window_started_at, last_code_hash, last_code_at |
| `email_changes` | A change of sign-in email waiting for both the old and the new address to confirm (links last a day). | person_id, new_email, old_token_hash, new_token_hash, old_confirmed_at, new_confirmed_at, completed_at, cancelled_at, expires_at |

### 4.2 Organisations

Who owns cases and pays, who belongs, and how they want to be told about things.

| Table | In plain words | Key fields |
|---|---|---|
| `organisations` | The account that owns cases and pays: a person's own practice or a team (agency, chambers, NHS team). Every case belongs to exactly one. | name, kind (personal/team), region, billing_profile_id, policy (required template, retention limits), created_at, closed_at |
| `memberships` | Who belongs to which organisation and in what role. One person can be in several organisations; leaving ends the membership but keeps the history. | organisation_id, person_id, role (owner/admin/expert/assistant/viewer), started_at, ended_at |
| `invites` | An invitation to join an organisation, sent by email, valid for 7 days, used once. Only a scrambled copy of the link's secret is kept. | organisation_id, email, role, invited_by, token_hash, status, expires_at, accepted_at, accepted_by, cancelled_at |
| `billing_profiles` | Who an invoice is from: name, address and tax number of the organisation or expert issuing it, with their own invoice numbering. | owner_type, owner_id, legal_name, address, tax_number, currency, next_invoice_no |
| `notification_preferences` | How a person wants to be told about things, per organisation (in-app, email, daily digest). | person_id, organisation_id, channel, enabled, digest, muted_kinds[] |
| `support_access_grants` | A time-limited permission the named expert gives Avodeck support to look at one case (at most 24 hours). Created by foundation (migration 0030); slice O builds the routes. Kept after the case is deleted as the record of consent. | case_id, granted_by, granted_to (empty: any staff member), reason (short code), granted_at, expires_at, revoked_at |
| `custody_transfers` | Support's record that a served case's records pass to a custodian (a person, or an organisation whose owners and admins then hold them) when the named expert dies or can no longer act; read-only access for the custodian. Created by foundation (migration 0032); slice O builds the route behind the flag `support_custody_transfer`. Kept after the case is deleted. | case_id, from_person_id, to_person_id or to_organisation_id, evidence_note (short, about the expert), transferred_by (staff), transferred_at, revoked_at |
| `case_replacements` | A served case's replacement: the new case, the case it replaces and whether the instructing party consented to the bundle being copied. Written only by `app.create_replacement_case()` (foundation, migration 0033) for slice O's replacement route; never changed; kept after deletion as the record of consent. | case_id (the new case), replaces_case_id, instructing_party_consented, recorded_by, recorded_at |
| `support_staff` | Who works for Avodeck support. Added and removed by hand in SQL (`docs/ops/support-staff.md`); no route writes it. | person_id, added_at, removed_at |
| `support_accounts` | An account Avodeck support created for a new person (for example an expert trying Avodeck): no password (the person sets their own from an emailed link that lasts 1 hour, then MFA) and no team (a team's own owners and admins invite). `invited` until the person first completes MFA, then `active` (derived, not stored). Slice O, migration 1012; read and written only through staff-only database functions. | person_id, created_by, created_at, last_sent_at |

### 4.3 Case

One instruction: who it's for, who's involved, what was asked.

| Table | In plain words | Key fields |
|---|---|---|
| `cases` | One instruction to give expert evidence. Belongs to one organisation and has one named expert whose evidence it is. Everything else in a case hangs off this. Points at the bundle it reads (ADR 0034); more than one case may point at the same bundle. | organisation_id, bundle_id, named_expert_id, verification_duty_roles, jurisdiction, case_type, specialty, expert_role, pack_versions, label ("Mrs A"), subject_status (living/deceased/minor), party_role, court_track, due_date, period_start, period_end, stage, status, on_hold, retention_policy, delete_after, settled_at, closed_at |
| `case_members` | Other people added to a case (assistant, supervisor, co-expert, viewer). They can help or view; only the named expert signs and verifies. | case_id, person_id, case_role, added_by, added_at, removed_at |
| `case_parties` | The people and organisations on each side of the claim (e.g. the claimant, a GP and a hospital trust). | case_id, role_key, name, representative (name and representative encrypted under the case key) |
| `case_instructing_parties` | Who instructed the expert (usually one firm; two for a joint expert), with dates if the firm changes. | case_id, type_key, name, firm, email, reference, effective_from, effective_to, replaces_id (joint = two or more current rows; no stored flag) |
| `case_links` | Connections between cases (a related inquest, a previous instruction, a case this one replaces). Links never share data. | case_id, linked_case_id, kind |
| `instruction_versions` | Each letter of instruction or set of oral instructions, in order. Questions belong to one of these. Foundation creates the table (migration 0019); slice C fills it. | case_id, version_no, kind (pack key: letter/supplementary/oral), document_id, received_on, locked_at, locked_by (oral wording is in `case_instructions`) |
| `case_instructions` | The words of oral instructions, one record per oral instruction version and date received, typed or from dictation. Slice C. | case_id, instruction_version_id, text (encrypted), source (typed/dictated), transcript_id, received_on |
| `case_subject_identity` | The subject's own name, other names and date of birth, each sealed with the case key, so identifier stripping can hide them (ADR 0026). Named expert writes; the worker reads. Slice C. | case_id, name, other_names, date_of_birth |
| `case_subject_keys` | A keyed hash of the subject's identifier, for the duplicate-case warning. The identifier itself is never stored. Slice C. | case_id, key_hash |
| `conflict_answers` | The expert's answers to the conflict-of-interest questions (keys from the jurisdiction pack's `conflicts.yaml`), which feed their declaration. Slice C. | case_id, question_key, answer (yes/no), detail (encrypted; only with yes), answered_by, version, created_at, updated_at |
| `conflict_answer_history` | Every conflict answer as it was given or changed, written only by a database trigger; append-only. The answers behind a declaration are the latest rows before it; a newer row means the declaration is out of date. Slice C. | case_id, question_key, answer (yes/no), detail (encrypted), answered_by, created_at, recorded_at |
| `conflict_declarations` | Each time the expert declares conflicts (at the start, or mid-case). Append-only; the latest is current. Slice C. | case_id, outcome (none/disclosed), declared_by, created_at |
| `case_withdrawals` | Why the expert withdrew from the case (one per case; the case moves to `withdrawn` in the same transaction). Slice C. | case_id, reason (encrypted), withdrawn_by, created_at |
| `questions` | The questions the expert has been asked to answer, word for word from the instructions. | case_id, instruction_version_id, number, text_verbatim, short_title, source_word_ids[], para_ref, kind, outside_expertise, answer_parts[], outside_expertise_source, status, confirmed_text, seeded_issue_id, removed_at |
| `assumptions` | Things the instructions tell the expert to assume. | case_id, instruction_version_id, number, text_verbatim, source_word_ids[], para_ref, status, confirmed_text |
| `instruction_extractions` | One record per letter read by `extract_questions`: counts kept and refused, whether it reopened the set. Counts only. Slice C. | instruction_version_id, case_id, job_id, questions, assumptions, rejected, reopened, model_task, prompt_version |
| `prefill_suggestions` | Case details T-04 suggested from the letter, each citing its words, waiting for the expert to accept or dismiss. Never applied to the case by the server. Slice C. | case_id, instruction_version_id, field, value (encrypted), word_ids[], status (suggested/accepted/dismissed), decided_by, decided_at, model_task, prompt_version |
| `prefill_runs` | One record per `prefill_case` run: suggestions kept and refused. Counts only. Slice C. | case_id, job_id, kept, rejected |
| `focus_issues` | **Decision 0039, flag `focus_filter`.** The issues in play in the case: each taken word for word from the instruction letter (or added by the expert), confirmed or edited by the named expert. Foundation creates the table (migration 0077); slice C fills it. | case_id, instruction_version_id, number, text_verbatim (encrypted), source_word_ids[], origin (letter/expert), status (suggested/confirmed/edited/removed) |
| `focus_terms` | **Decision 0039, flag `focus_filter`.** The search words that widen an issue: from the specialty pack's `focus_topics.yaml`, suggested by the model (T-06c, flag `focus_ai_terms`) or typed by the expert, each accepted or removed by the named expert. Words, never facts. One row for each issue, topic and word, with the pack's attributes for that topic (migration 0386). Foundation creates the table (migration 0078); slice C fills it. | case_id, issue_id, term, origin (pack/ai/expert), pack_topic_key, status (suggested/accepted/removed), auto, strength (strong/moderate/weak), strength_conditions, guards, enabled_by_expert |
| `focus_versions` | **Decision 0039, flag `focus_filter`.** The confirmed set of issues and accepted words at the moment the named expert confirmed it, numbered in order; each change of words makes a new version. Never edited. Foundation creates the table (migration 0079); slice C writes it through `POST /cases/{case_id}/focus/confirm`. | case_id, version_no, issue_ids[], term_ids[], confirmed_by, confirmed_at |
| `focus_settings` | **Decision 0039, flag `focus_filter`.** One row per case, made when the expert gives the date of the event the case is about (optional; empty means none). Slice C writes it (migration 0391) through `PUT /cases/{case_id}/focus/index-date`; confirming writes it into the version's snapshot (`index_date`), so a change waits for a confirm like any other. **Decision 0048:** also the period the expert reads in full (`period_start`, `period_end`, migration 9019, foundation; the end is never before the start), set through `PUT /cases/{case_id}/focus/period`, frozen into the version with the pack versions, the rule set and the routes. | case_id, index_date, period_start, period_end, created_at, updated_at |
| `focus_case_choices` | **Decision 0039 (amended), flag `focus_filter`.** One row per case, written with the case from the named expert's account default at that moment (`people.focus_review_default`; migration 0092, a trigger on `cases`, so a replacement case gets one too) and changed only when the named expert switches focused review on or off for that case (migration 0087, foundation; slice C writes it through `core/contracts/focus.set_case_choice`). Changing the account default later changes no case already made. Never deleted by switching; the focus versions already confirmed are kept. | case_id, enabled, set_by, set_at, created_at |

### 4.4 Bundle

The records received, every page and word, and the facts found on them.

A bundle's pages and documents belong to the bundle, not to any one case (ADR 0034); a case reaches them through `cases.bundle_id`. Tables below with `case_id` are a case's own reading of the bundle (checks, reads, corrections) and keep it even when the bundle is shared; tables with `bundle_id` are the bundle's own structure.

| Table | In plain words | Key fields |
|---|---|---|
| `bundles` | The pages and documents received, shared by every case that points at it. Outlives the case that created it: a case cannot cascade-delete a shared bundle. | source_case_id (lineage only, never read for access or delete), page_count |
| `documents` | Each file received (records, instructions, witness statements, court bundles…), with who sent it and when. Split into pages. `one_pass`: the one pass (ADR 0050) was left to scan and cut it, so it finishes that way. One page row for each page of a file (unique on document and source index). | bundle_id, kind, filename, storage_path, sha256, pages, received_on, obtained_how, bundle_version, unreadable_reason, one_pass |
| `document_scans` | The safety scan of each received file, what kind of file it turned out to be, and when it was split into pages. With the one pass: what the scanner was sent, and the file's first page number, fixed before any page is drawn. | document_id, bundle_id, clean, signature, media_type, scanned_at, split_at, sha256, size_bytes, first_page_no |
| `document_parts` | Which files came inside another file (an email's attachments, a zip's files), in order. Each part is a document of its own. | bundle_id, parent_document_id, document_id, part_no, media_type, size |
| `exhibits` | Files that can't be paged, such as audio, video or X-ray images; listed but not read by Avodeck. | bundle_id, document_id, media_type, size, storage_path, sha256, note |
| `pages` | Every page of every document, with its permanent page number. Facts and reads point at pages. | bundle_id, document_id, bundle_page_no, source_type, image_path, text_source, ocr_confidence, handwriting, rotation, straightened, duplicate_of_page_id, superseded_by_page_id, split_of_page_id, quarantined (reason, by, at), unreadable, needs_clearer_copy, relevance, language, transcribed_by_expert_text, reading |
| `page_analysis` | The worker's working notes on each page: how far it got, the fingerprints used to find duplicates, printed dates, the sealed extraction and whether a person must check it. | page_id, bundle_id, stage, word_count, typed_words, phash, minhash, printed_dates, availability_evidence, extraction (sealed), needs_human, reason, model_id, duplicate_status, duplicate_version, references_checked_at |
| `page_embeddings` | One search vector per page, made from the page's words after identifiers are stripped, with the embedder that made it; a page embedded by an older model is embedded again. | page_id, bundle_id, model, embedding, created_at, updated_at |
| `entry_embeddings` | One search vector per record entry, for the focused review's meaning search, made from the entry's own words after identifiers are stripped. It is deleted when the entry's words change and made again at the next sort (ADR 0048, 0155). | entry_id, bundle_id, model, embedding, created_at, updated_at |
| `pipeline_runs` | A bundle job cut into page batches (ADR 0038): its state, batch size, window and the date anchor frozen at plan time. Numbers, ids and one date only. | job_id, case_id, state, batch_pages, window, child_queue, date_anchor, planned_at, ready_at, reopened_at, finished_at, closed_at, closed_by_job_id |
| `pipeline_batches` | One batch of about 100 pages in one phase of a run, and the child job that reads it. | id, run_job_id, case_id, phase, seq, first_page_no, last_page_no, page_count, child_job_id, completed_at |
| `page_quarantines` | Pages that may belong to someone else: suggested, confirmed by the named expert or undone; once the instructing party is told or the pack's days pass, the page's image and text are deleted and it keeps its number. | case_id, page_id, status, reason, suggested_by, confirmed_by, confirmed_at, closed_by, closed_at, purged_at, prior_facts, version |
| `page_replacements` | A clearer copy of a page: the later document that replaces it and, once split, the new page that supersedes it. | case_id, page_id, document_id, new_page_id, requested_by, linked_at |
| `ocr_words` | Every word read on a page, with where it sits. Facts cite these words, which is how every fact points to its exact place. | page_id, word_index, text, polygon, confidence, source (ocr/embedded/expert) |
| `facts` | A single thing found on a page (a consultation, a result, a prescription…), linked to the exact words it came from. Suggested by the computer, then checked by the expert. | case_id, page_id, kind, fields, value (plain only on rows from before 0242), value_sealed (sealed with the case key, ADR 0032), word_ids[], bbox, event_date, date_basis, date_word_ids[] (0165), available_at, availability_basis, status, version, model_task, model_id, prompt_version |
| `fact_verifications` | The history of every check the expert made on a fact (correct, not right, changed). Never edited. | case_id, fact_id, person_id, seq, action (correct/not_right/edit/move/remapped; `remapped` rows come from the reading job with no person), old_value, new_value, old_value_sealed, new_value_sealed (0242), old_fields, new_fields, old_word_ids, new_word_ids, old_page_id, new_page_id, reason, correction_id, old_event_date, new_event_date, old_date_basis, new_date_basis (0227: a change of date is logged and hashed; rows before it hash as they were), at, prev_hash, hash |
| `second_readings` | Another reading of a page we couldn't read (T-10, ADR 0030): one row per page, its status, a reason code, and the model's copied lines sealed with the case key. Never merged into the expert's text. A page read again with OCR for its boxes records the OCR model (0230) and an `ai_calls` row (PV-18). | case_id, page_id, status, reason, lines, requested_by, requested_at, finished_at, ocr_model_id |
| `transcript_views` | What the reader saw while reading by transcript: which entry, how long, or that a page's picture was opened. The server adds them up to decide a page is read; that read goes into `page_reads` with `via = 'transcript'`. Never edited. | case_id, page_id, person_id, entry_id, dwell_ms, picture_opened, at |
| `page_reads` | Proof the expert read each page: who, when, how long, and which picture of it (`source_version_id`, 0250; null on earlier reads). Never edited; each row is chained to the last so tampering shows. | case_id, page_id, person_id, seq, at, dwell_seconds, counts_for_citing, source_version_id, prev_hash, hash |
| `fact_flags` | Facts the expert marked to come back to under "points against" (`points`), and checked facts the reading job flagged "Please check" after a page was read again (`recheck`, no person); also a new result whose name, figure and unit are not printed on one row, or that has no value (F149). | case_id, fact_id, person_id, flagged_for, at |
| `word_corrections` | The named expert's reading of words the computer misread (decision 0018). Sealed; the computer's reading in `ocr_words` is kept. A later reading of the same words, or new words for the page, replaces it. Belongs to a page (no case_id); goes with the page, and with a purged quarantined page. | page_id, word_ids, text (sealed), person_id, created_at, superseded_at |
| `page_turns` | How a page is turned for reading on screen 09 (0213). Display only: the picture, `pages.rotation`, the words and every fact stay as they were, and nothing is read again. One row per page, the latest turn; set by anyone allowed `page.rotate`. Belongs to a page (no case_id); goes with the page. | page_id, degrees (0/90/180/270 clockwise), person_id, updated_at |
| `clips` | A picture of part of a page that the expert keeps for the report (decision 0040, 0235). Cut on the server from the stored page at 300 dpi (long side at most 3600 px), sealed with the case key under `cases/{case_id}/clips/{clip_id}.jpg` (removed with the case). The region is four fractions of the page as shown (turned by `page_turns` at the time, `rotation`); the name is sealed. Cutting is not reading: it records no read and shows no suggestion. Only the name and `removed_at` ever change; a removed clip keeps its picture so a figure already placed from it still shows. Case-level row-level security. | id, case_id, page_id, region, rotation, label (sealed), image_path, sha256, width_px, height_px, created_by, created_at, removed_at |
| `page_transcriptions` | Every typing of an unreadable page by the expert (the page keeps only the latest), sealed, with who and when. Append only; no case_id; goes with its page (0228, audit 16 PV-12). | page_id, person_id, text (sealed), at |
| `page_changes` | Every change of a page's relevance or "clearer copy needed", with the earlier value, who and when. Append only; no case_id; goes with its page (0228). | page_id, person_id, field, old_value, new_value, at |
| `fact_flag_history` | A fact flag that was taken off: who set it and when, who removed it and when (a trigger on the delete of `fact_flags`). Append only; no case_id; goes with its fact (0228). Case-level: read only through the fact's case, so the other case on a shared bundle (ADR 0034) does not see it. `page_transcriptions` and `page_changes` are page-level (they keep earlier values of the shared page row) and are read by every case on the bundle. | fact_id, page_id, flagged_for, flagged_by, flagged_at, removed_by, at |
| `transcript_files` | The SHA-256 of each records-transcript file (Word or PDF) as the job built it; the download checks the stored file against it and refuses a changed one (409 `hash_mismatch`), and sends it as `X-Content-SHA256`. Append only; no case_id; goes with its job (0229). | job_id, fmt, sha256, at |
| `page_notes` | The expert's own bookmarks and private notes on a page, screen 09 (0214). Kept per person and page; only that person sees them (RLS); not part of the records, not reading, never cited and never sent to AI. The note is sealed. Removed when both are cleared. Belongs to a page (no case_id); goes with the page. | page_id, person_id, bookmarked, note (sealed), created_at, updated_at |
| `missing_items` | Documents mentioned in the records but not in the bundle, to ask for. | case_id, description (sealed), citing_page_id, reference_key, word_ids, reference_date, status, reason (sealed), received_page_id, version |
| `record_gaps` | Periods where a record source seems to go quiet (possible missing records). | case_id, source_type, fact_kind, gap_start, gap_end, last_page_id, confirmed, version |
| `record_entries` | Where each entry starts and ends on a page, for the records transcript (ADR 0028). Holds no text. | bundle_id, page_id, kind, first_n, last_n, author_role, specialty, event_date, date_basis, extraction_version |
| `entry_focus_scores` | Which pile (match, possible, always, unreadable, none) each record entry falls in for the confirmed focus issues, with a 0 to 1 score and the ids of the matched terms. `core` says it is in the must-read core and `core_reason` why (period, undated, kind, source), kept apart from the pile (ADR 0048, 0154). Holds no text (ADR 0039, 0148). | entry_id, case_id, focus_version_id, band, score, matched, core, core_reason |
| `entry_focus_raises` | Every place each search of the focused review found, one row per entry, search and place, with a label when the mention reads as absent, past or about the family. A row can only raise an entry. Ids and keys, no text (ADR 0048, 0154). | entry_id, case_id, focus_version_id, route, reason_key, mention, term_id, word_ids, model_id, prompt_version |
| `focus_route_runs` | How each search went for a focus version (ran, partial, failed, off): entries looked at, raised and not covered, and the packs and rules used (ADR 0048, 0154). | case_id, focus_version_id, route, status, considered, raised, not_covered, missed_entry_ids, pack_versions, rule_set, started_at, finished_at |
| `focus_ai_reads` | The answer of the AI read (T-07d) for each entry it was given, one row per entry and focus version, or that it got no valid answer. Ids and closed keys, no text. The lowest grade is kept for the record and never shown While it is being asked about it says so, so no other job asks too (ADR 0048, 0156, 0159, 0164). | entry_id, case_id, focus_version_id, status (asking/read/not_read/not_eligible/stale), not_eligible_reason, grade (clear/may/none/cannot_assess), reason_key, word_ids, issue_results, assessed_word_ids, times_asked, model_id, prompt_version, batch_id, job_id, page_id, text_version_id |
| `page_source_versions` | The history of each page's picture, what the expert sees: one current row per page; a new picture (ingest, straighten, split, altered file) needs a new read. Patient-class hash, never logged (0180). | id, case_id, page_id, picture_sha256, rotation, straightened, source_event, legacy, from_at, superseded_at, created_at |
| `page_text_versions` | The history of each page's words, what the AI reads: a keyed fingerprint (HMAC from the case key) of the stored words, never logged (0180). | id, case_id, page_id, source_version_id, words_fingerprint, word_count, source_event, from_at, superseded_at, created_at |
| `page_review_obligations` | Why the named expert has to read a page's picture: core (in the period or always shown by the pack), a processing exception (no words, reading, listing or screening failed) or an AI grade that needs a read. Append-only; open is computed (no disposition and no named-expert read of that version). Keeps the entry as a snapshot, with no foreign key to it (0181). | id, case_id, page_id, source_version_id, origin, label_key, issue_id, run_id, entry_id, entry_kind, entry_first_n, entry_last_n, text_version_id, created_at |
| `page_review_obligation_transfers` | One obligation carried to a new picture, both halves of a split, or the kept page of a confirmed copy (only when picture and words are the same). Append-only (0181). | id, case_id, from_obligation_id, to_obligation_id, kind, at |
| `page_review_dispositions` | The one way an obligation ends without a read: transferred, or page removed by the named expert with MFA in the last 10 minutes. Append-only (0181). | obligation_id, case_id, kind, by_person_id, at |
| `case_review_ledgers` | How far a case's obligations are built. No row or no `reconciled_at` means not reconciled, never nothing to read. Any run that finished later than `reconciled_at` puts it in doubt, except the job that reconciled (0182). | case_id, initialised_at, reconciled_at, reconciled_job_id, pages_total, pages_versioned, pages_reconciled, created_at, updated_at |
| `focus_runs` | One immutable row for a run of the AI read: what was asked and with what. Update and delete raise (0184). | id, case_id, focus_version_id, model_id, prompt_version, prompt_hash, pack_versions, max_output_tokens, batch_settings, code_version, config_hash, started_at |
| `focus_run_events` | What happened to a run: a job joined or left, a batch sent or answered, an entry's state, the run finished. Append-only; ids, state codes and counts only. The run's status is computed from these (0184). | seq, case_id, run_id, kind, job_id, batch_id, entry_id, state, entries, at |
| `focus_run_results` | Each answer a run got about an entry, and the text version it was about. Append-only; a later answer points back at the one it supersedes. Content: grade and word ids (0184). | id, seq, case_id, run_id, entry_id, page_id, text_version_id, batch_id, status, grade, reason_key, word_ids, issue_results, assessed_word_ids, model_id, supersedes_id, at |
| `focus_job_marks` | When each AI read job of focused review reached its marks: the sort it follows finished, the first answer was stored, every entry had a terminal state. Timestamps only (0183). | job_id, sorted_at, first_ai_answer_at, screened_at, core_graded_at, created_at |
| `focus_batch_usage` | What each batch of the AI read cost: counts, tokens and milliseconds only, null where not measured (0183). | job_id, batch_id, entries, issues, calls, input_tokens, output_tokens, thinking_tokens, estimated_input_tokens, limiter_wait_ms, rate_limited, wall_ms, at |
| `stage_timings` | How long each pipeline stage took (P0b): one row for every run of a stage (job, stage and attempt), with its pages, milliseconds, slowest page, model calls, tokens and outcome. A page-batch child writes its own rows, so a run's total is their sum. Ids, counts and two closed labels, no text. Written by the worker from the numbers `steplog` measures; a timing that cannot be written never fails the job. Read with case view access; deleted with the case, first_page_ms, last_page_ms |
| `page_pictures_served` | The receipt (0233, rebuilt 0250): which person was sent which version of which page's full-size picture. Written and committed before the picture is sent, whether focused review is on or off; no receipt, no picture (503). A read names a version with a receipt, else 409 `not_shown` (`not_seen` for an entry read). It proves delivery to a person, not that they understood the page. Thumbnails do not count. | page_id, case_id, person_id, source_version_id, first_served_at, created_at |
| `focus_spot_checks` | The spot check of the "not matched" pile (ADR 0039): one seeded draw of entries for each confirmed focus version, and the named expert's answer (relevant or not relevant) for each drawn entry. Also the size the draw was meant to have (0239; empty means the old rule of five) and the expert's own words added during the check, which wait here until it is finished. An answer is never changed (0231). | case_id, focus_version_id, seed, sample_size, entry_ids, answers, words, words_applied_at, created_by, created_at, answered_at |
| `instructing_party_requests` | Emails asking the instructing party for missing or clearer records, and when they were sent. | case_id, items, body_text, sent_via, sent_at, message_id, follow_up_on, quarantined_page_ids |
| `pipeline_job_retries` | How many times a person has put one failed processing job back with "Try again" (at most 5 in its life). Numbers and ids only. | job_id, retries, created_at, updated_at |
| `case_processing` | The expert's controls over reading the bundle: a request to stop at the next page, and the opt-in to read it again with a newer model. | case_id, cancel_requested_at, cancel_requested_by, reprocess_opted_at, reprocess_opted_by, request_draft (sealed; the opened, unconfirmed email of screen 08b), ready_told_at, reopened_with_bundle |
| `processing_revisions` | ADR 0050: a numbered record of the case's processing each time the system changes a page's state, its facts or its regions. The number is what is compared; the hash is for audit. Append-only. | case_id, number, hash, created_at |
| `page_stage_results` | ADR 0049: that a stage (a lane, the sweep) has run on a page, at which version, and the answers behind it. | bundle_id, page_id, stage, stage_version, reading, answer_ids, failed, lane_reached, lane, action, reasons, reason_groups, facts, added, regions_raised, regions_open, sweep_recovered, sweep_answer_ids, flagged_word_ids |
| `page_regions` | ADR 0049 rule 3: parts of a page that look like facts and that no fact cites. Word ids and a reason code, never text. | bundle_id, page_id, word_ids[], reason, created_at, superseded_at |
| `fact_possible_duplicates` | ADR 0049 rule 4: two facts that may be the same record, until the expert says. | case_id, fact_id, other_fact_id, resolved_at |
| `late_fact_acknowledgements` | ADR 0050: the expert's acknowledgement of facts that arrived after they read a page. Append-only; current only while the page's result hash matches. | case_id, page_id, person_id, revision, at, fact_ids[], fact_versions[], result_hash |
| `fact_resolutions` | ADR 0049 rule 4: how the expert settled an incomplete fact, a conflict or a possible duplicate. Word ids, never values. Append-only. | case_id, page_id, person_id, revision, at, fact_id, result_version, item, field, choice, word_ids[] |
| `region_dispositions` | ADR 0050: what the expert found in a part of a page no fact covers. Append-only; the latest for a region counts. | case_id, page_id, person_id, revision, at, region_id, disposition |
| `own_eyes_checks` | ADR 0050: a page image checked by a person's own eyes. It makes no citable fact. Append-only; the limitation is sealed with the case key. | case_id, page_id, person_id, revision, at, image_sha256, region_id, outcome, fact_ids[], region_ids[], limitation_sealed |

**Progressive readiness (ADR 0050, migrations 0169, 0170 and 0173).** `pages` also has `state`, `state_reason` and `state_changed_at` (state-machines.md "Page"); `cases` has `processing_state`, internal progress that never replaces `status`; `facts` has `occurrence_id`, `entry_anchor`, `field_word_ids`, `alternate_word_ids`, `conflict_word_ids`, `answer_ids` (field names and word ids, never values) and `needs_resolution` (`incomplete`, `conflict`, `possible_duplicate`, `late`): a fact whose set is not empty cannot be verified or cited. Migration 0244 adds `facts.result_version`, which rises each time the system (never the expert's own check) changes what a fact says or what is open on it; the reader's events are made against it.

### 4.5 Understand

How facts relate to the questions, and what the checks found.

| Table | In plain words | Key fields |
|---|---|---|
| `fact_question_links` | Which facts relate to which question (suggested by the computer, confirmed by the expert). | fact_id, question_id, status, reason |
| `check_config` | The expert's on/off choices for "Things to look at" checks, any window they changed, and the checks they add themselves (a name and a "not followed up" rule). | person_id, check_key, enabled, window_days, label, custom |
| `findings` | Things a check found for the expert to decide on, with the evidence pages. | case_id, check_key, rule, gentle, evidence_fact_ids[], evidence_page_ids[], status (open, gone), decision, reason, run_id |
| `check_runs` | Each time the checks ran on a case, with the pack version and which checks ran and how many entries the labels counted as the action. | case_id, job_id, pack_version, checks, acted_on |
| `case_guideline_versions` | Which guideline version a case was shown, so a later change to the guidance table shows a notice. | case_id, code, version_label, table_reviewed_at, entry_hash |
| `availability_overrides` | The expert's corrections to when an item became available to the clinician. | case_id, fact_id, available_at, unknown, reason, at |
| `consultation_notes` | Each person's private note on a consultation (only its author sees it). | case_id, fact_id, person_id, text |
| `guideline_versions` | Which version of a guideline was in force on which dates (shared, not patient data). Not a database table: read from the overlay pack's `guidelines.yaml` with `pack.guidelines()` (ADR 0016). | jurisdiction, specialty, source, guideline_code, title, version_label, in_force_from, in_force_to, url, licence, table_version, reviewed_at |
| `comments` | Notes between people on a case (e.g. a supervisor's comment on a paragraph). Never in reports. | case_id, author_id, target_type, target_id, text, at, resolved_at |

### 4.6 Write

The expert's own reasoning and words.

| Table | In plain words | Key fields |
|---|---|---|
| `points` | Facts sorted for or against, for each question. | case_id, question_id, fact_id, side, status, reason |
| `range_notes` | The expert's note on what other reasonable clinicians might have done. | case_id, question_id, text |
| `relevant_facts` | Checked facts the draft does not use yet that may bear on it (T-14b), until used or dismissed. | case_id, question_id, fact_id, why_relevant, status |
| `witness_claims` | Statements in a witness statement compared with the records. | case_id, document_id, text_verbatim, word_ids[], verdict, fact_ids[], status |
| `witness_comparisons` | Each request to compare a witness statement with the records (T-14c job). | case_id, document_id, job_id, status, claims |
| `opinions` | The expert's own words answering each question, with citations to checked facts. | case_id, question_id, body, citation_refs, clip_refs, view, provisional, test_text, has_words, updated_at, etag |
| `opinion_versions` | Every saved version of an opinion, so earlier wording can be seen or restored. | opinion_id, version_no, body, citation_refs, clip_refs, test_text, saved_at, saved_by |
| `lint_issues` | Gentle warnings about wording (uncited facts, loaded words, outside expertise) and why the expert dismissed them. | case_id, opinion_id or paragraph_id, sentence_index, type, words, dismissed_reason |
| `opinion_lint_checks` | Whether the model check ran on the saved text of an opinion, readable by everyone who may view it (so a check that could not run never shows as passed). | opinion_id, opinion_version, model_answered |

### 4.7 Report

Built reports, what was frozen at signing, and who received them.

| Table | In plain words | Key fields |
|---|---|---|
| `report_versions` | Each built report (draft, served, supplementary, answers). Once signed it can never change. | case_id, version_no, type, display_name, docx_path, pdf_path, sha256, locked_at, withdrawn_at, withdrawn_reason, prev_version_id |
| `report_snapshots` | Frozen copies taken at signing (CV, declarations, signature, template, pack and guideline versions, instructions, conflicts) so later changes never alter a served report. | report_version_id, kind, content_ref, sha256 |
| `report_paragraphs` | The paragraphs of a built report, so changes can be traced. | report_version_id, para_no, section, content_control_id, text, question_id |
| `citations` | Each page reference in a report, with a frozen copy of the fact as it was when cited. | paragraph_id, fact_id, fact_version, value_snapshot, quote_verbatim, page_id |
| `report_servings` | Who each served document was sent to, when and how (several recipients for a joint expert). | report_version_id, recipient_party_id, served_on, sent_via |
| `final_check_runs` | Results of the final check before signing, with a marker of the pack's required contents and page limits it used (an older one must be run again), and, with `PIPELINE_PROGRESSIVE_READY` on, the processing revision and manifest hash it ran on. | case_id, report_version_id, results, passed, rules_sha, processing_revision, manifest_hash, at |
| `report_page_manifests` | The page manifest a version was signed with (ADR 0050, flag `PIPELINE_PROGRESSIVE_READY`): one row for each page, ids, states, counts and codes only, never page text. Never changes. | report_version_id, case_id, revision_number, manifest_hash, manifest_rows |
| `spot_checks` | A colleague's check of a sample of cited facts through an expiring link. | case_id, reviewer_email, fact_ids[], token_hash, code_hash, code_attempts, expires_at, responses |
| `spot_check_address_tries` | How many times one address has tried any spot-check link in the last 15 minutes (20 are allowed); the address kept only as a hash, the row deleted after a day. | address_hash, tries, window_started_at |
| `report_settings` | The case's report choices: citation style and the declaration version the expert acknowledged. | case_id, citation_style, acknowledged_declaration_version |
| `report_section_texts` | Sections the expert writes themselves (outside the opinions), sealed with the case key. | case_id, section, body, citation_refs, clip_refs, version |
| `report_section_versions` | Every body the expert saved for a section, with who and when; never changed (audit 16, PV-12). | section_text_id, version_no, body, citation_refs, clip_refs, recorded_by, created_at |
| `report_builds` | How each draft was built: citation style, template or fallback, page count, pack versions a hash of the title page, conflicts statement, added declaration lines and confirmed questions, and one of the opinions and report sections it was built from (signing refuses a draft either has moved on from), a marker of the wording and layout it was built with (an older one must be built again), and a hash of everything it printed ("Check my report" builds a new draft only when that would differ). | report_version_id, job_id, citation_style, template_id, template_fallback, page_count, pack_versions, clips, front_matter_sha, writing_sha, builder_version, printed_sha |

### 4.8 Money

Time, invoices and corrections.

| Table | In plain words | Key fields |
|---|---|---|
| `time_entries` | Time the expert spent, by stage, for invoicing. | case_id, person_id, stage, started_at, ended_at, seconds, adjusted_by_expert |
| `time_estimates` | The expert's time estimate per workflow step; a change is a new row, the newest counts; never changed or deleted. | case_id, stage, hours, fee (optional fixed fee), created_by, created_at |
| `invoices` | Invoices sent to instructing parties; never changed once sent. | case_id, billing_profile_id, number, lines, total, currency, tax, tax_rate, issuer (with bank details), statements (the pack's invoice lines) and estimate_amount (snapshots when drafted), status (draft/sent/part_paid/paid/written_off), paid_amount (sum of payments), pdf_path, sent_at |
| `invoice_payments` | Each payment received on a sent invoice; never changed or deleted. No case_id: seen and recorded through its invoice's case, and goes with the invoice (cascade). | invoice_id, amount (> 0), recorded_by, recorded_at |
| `credit_notes` | Corrections to a sent invoice. | invoice_id, number, amount, reason, issued_at |

### 4.9 Court

Everything after serving: deadlines, hearings, questions, meetings and court bundles.

| Table | In plain words | Key fields |
|---|---|---|
| `court_directions` | Orders from the court that set or change deadlines and hearings. | case_id, made_on, reference, text, created_deadline_ids[] |
| `deadlines` | Every date that matters (questions due, meeting, trial), worked out from the pack or a court order. | case_id, kind, rule_ref, due_on, calendar, source (pack/direction/manual), pack_version, done_at, cancelled_at |
| `deadline_changes` | Every time a deadline moved and why (extension, new order). | deadline_id, old_due_on, new_due_on, reason, source_id, at |
| `hearings` | Trials and other hearings, with adjournments kept as history. | case_id, type, starts_on, ends_on, venue, status, replaced_by_hearing_id |
| `written_question_rounds` | Each batch of written questions from a party, with its deadline. | case_id, from_party_id, received_on, deadline_id |
| `written_questions` | Each written question and the expert's answer. | case_id, round_id, rule_ref, number, text_verbatim, word_ids[], classification, paragraph_ids[], answer_text, status |
| `opposing_reports` | Each other side's expert report registered for checking, with when it was checked and the positions compared. | case_id, document_id, received_on, expert_name, expert_role, job_id, checked_at, claims_found, claims_expected, positions |
| `opposing_claims` | Statements in the other side's expert report checked against the pages they cite. | case_id, document_id, text_verbatim, word_ids[], cited_page_ref, cited_value, status, checked_by, evidence_word_ids[], expert_confirmed |
| `report_changes` | Corrections or changes of opinion after serving, which become a supplementary report. | case_id, kind, paragraph_id, old_text, new_text, reason, dependent_paragraph_ids[], supplementary_version_id |
| `expert_meetings` | A meeting of experts and the document they sign (e.g. joint statement). | case_id, type, discussion_on, sign_by, send_by, status, signed_document_id, signed_hash |
| `expert_meeting_participants` | Everyone in that meeting (any number, any discipline, on Avodeck or not). | meeting_id, name, discipline, side, person_id (if on Avodeck) |
| `agenda_versions` | Each version of the meeting agenda. | meeting_id, version_no, document_id, received_on |
| `agenda_items` | Each agenda question with each expert's position. | agenda_version_id, number, text_verbatim, own_position, other_positions, agreed, reason, served_paragraph_ids[], deviation_status |
| `court_bundles` | The court's own paginated bundle, in versions as it is re-issued. | case_id, document_id, version, section_prefix, superseded_by_id, pages, received_on |
| `concordance` | Which of our pages is which page in a court bundle version. | case_id, court_bundle_id, page_id, trial_page_no, score, method, confirmed |
| `concordance_history` | What a concordance row held before the expert changed it (append only; no case column: it belongs to its row). | concordance_id, court_bundle_id, page_no, previous_trial_page_no, previous_method, previous_score, previous_confirmed, new_trial_page_no, changed_by |
| `trial_pack_settings` | What the expert chose to put in the trial pack. | case_id, sections[], include_guidance, hearing_id, requested_job_id, version |
| `trial_packs` | The large-print pack for a hearing; marked stale if new material arrives. | case_id, hearing_id, sections, pdf_path, sha256, built_at, stale |
| `offline_packages` | The encrypted copy for the witness box, per device. | case_id, hearing_id, device_label, format_version, built_at, expires_at, revoked_at, stale |
| `readiness_replies` | The expert's own reply to each readiness question, sealed. | case_id, question_no, reply, replied_at, replied_by, version |
| `trial_notes` | A sentence of a note found in no served document, sealed, with the expert's choice (tell, leave out). | case_id, text_sha256, text, choice, decided_at, decided_by |

### 4.10 Close

Stopping and proving deletion.

| Table | In plain words | Key fields |
|---|---|---|
| `legal_holds` | A stop on deletion while litigation or an appeal continues. | case_id, reason, set_by, until, released_at, released_by |
| `deletion_certificates` | Proof of what was deleted and when, sent to the expert and instructing party. Counts, hashes and dates only (rule 6). | case_id, deleted_at, counts, hashes, log_chain_heads, backup_expiry_on, sent_to |
| `deletion_ledger` | A list of deleted case IDs, replayed after any backup restore so deleted cases never come back. | case_id, deleted_at, created_at |

### 4.11 System

The machinery behind everything: keys, jobs, notifications, logs.

| Table | In plain words | Key fields |
|---|---|---|
| `case_keys` | The case's encryption key (scrambled by the key service); destroying it makes the case unreadable. | case_id, wrapped_key, key_ref, created_at, destroyed_at |
| `jobs` | Background work (processing a bundle, building a report) and its progress. | case_id, kind, status, priority, attempts, step, pct, eta_seconds, step_done, step_total, code_version, error_code, requested_by, last_granted_at |
| `job_steps` | The steps of a job that have finished, so a retried or requeued job skips them (F6). | job_id, case_id, step, created_at |
| `deferred_work` | A follow-up a route must not lose if the server stops after saving (an email, or a named call a slice registered), written with the request and delivered by the worker, retried, at least once. The contents (address, one-time code, link) are sealed under the cell key and gone when the row ends; a row lives at most 7 days. No role reads it directly. | kind (`mail` or `call`), name (template or call name), sealed, requested_by, status (`pending`, `done`, `failed`, `expired`), attempts, run_after, expires_at, last_error (type name only), created_at, finished_at |
| `ai_request_slots` | Each attempt by a job to call Claude via Bedrock, against the requests-per-minute ceiling of its provider (Bedrock's account-wide on-demand ceiling; the direct API's own, ADR 0036); each provider has its own pool; grants go to whichever waiting job was least recently granted one, so one job cannot starve another. Worker-only. | job_id, case_id, requested_at, granted_at, in_flight, provider |
| `job_support_actions` | Each time Avodeck support resumed a paused job or requeued a failed one, with what the job was before (so a requeue that resets attempts keeps the history). Ids and codes only; goes with its job (migration 0035). | job_id, action (resume/requeue), reason_code, from_status, error_code, attempts, person_id (staff), created_at |
| `job_kind_actions` | The case action each job kind needs; `app.enqueue_job()` looks it up, so a caller cannot choose a weaker one. It also says whether the kind is interactive (the queue and priority are pinned by it) and how many jobs of the kind a case may have queued or running (default 5; the sixth is refused with 429 `too_many_jobs`). A slice that adds a job kind adds its row here. | kind, action, interactive, max_active |
| `job_lock_scopes` | Job kinds that take the narrower queue lock `case:<id>:<scope>`: one at a time per case within a scope, alongside the case's other jobs. Kinds writing the same rows share a scope. A slice adds its row in its own migration. | kind, scope |
| `scheduled_runs` | One row per daily job per date it ran, so a missed date catches up exactly once (F28). | name, run_date, started_at |
| `uploads` | A file being sent in 8 MB chunks: which chunks have arrived, and the document it became. | case_id, person_id, kind, filename, size, sha256, chunk_size, chunk_count, received, status, document_id, append, expires_at, completed_at |
| `notifications` | Messages shown in the app or emailed (never with patient details). | person_id, organisation_id, case_id, kind, in_app, created_at, read_at, emailed_at, held_at |
| `feature_flags` | Switches that turn features on for everyone, a region, an organisation or a person. | key, scope, scope_id, enabled |
| `audit_log` | Every important action: who, for which organisation, on which case, what. Chained so tampering shows. Kept as metadata after a case is deleted. | person_id, organisation_id, case_id, action, target, at, prev_hash, hash |
| `chain_checks` | Where the worker's run-time check of the hash chains has got to, and how many breaks it has named (ids and counts only). | name, last_seq, last_hash, last_case, breaks, last_break_at, created_at, updated_at |
| `case_purge_marks` | Names the case being purged for the length of the purge's own transaction, so the guards that protect history rows let the purge, and only the purge, remove them. Closed to the app roles; read through `app.case_is_purging`. | purged_case, xid |
| `idempotency_keys` | The first answer to a request sent with an `Idempotency-Key`, kept for 24 hours so a repeat (double click, retry) does the work once (F27). | person_id, key, case_id, fingerprint, status_code, response_body (sealed), created_at, expires_at |
| `rate_limit_hits` | How many requests a person has made to each endpoint in the current minute, so a person over `API_RATE_PER_MINUTE` is told to slow down (429 `slow_down`). | person_id, endpoint, window_start, hits, created_at |
| `ai_calls` | A record of each AI call (which model, which prompt version, how many tokens), never the content. | case_id, person_id, task_id, model_id, api_version, job_id, region, prompt_version, input_tokens, output_tokens, outcome, at |
| `transcripts` | Finished dictation text the expert kept (encrypted under the case's key). | case_id, person_id, context, text, duration_seconds |
| `may_matter` | New records after serving that might affect an answer, for the expert to look at. | case_id, fact_id, question_id, why, seen_at |


**How the main pieces connect:** a **person** has **memberships** in **organisations** and may be an **expert**. An organisation owns **cases**; each case has one **named expert** and optional **case members**. A case receives **documents**, split into **pages**; **OCR words** sit on pages; **facts** cite those words. The expert's **page reads** and **fact verifications** make facts citable. **Opinions** cite facts through **citations**; a **report version** gathers them and, once signed, is frozen with its **snapshots** and **servings**. Court work (**directions, deadlines, hearings, written questions, meetings, court bundles**) hangs off the case. **Legal holds**, **deletion certificates** and the **deletion ledger** govern how it ends.

---

## 5. API

### 5.1 Conventions

- **Base path:** `https://{region}.api.avodeck.com/v1` (UK first: `uk.api.avodeck.com`), served by FastAPI in that region (UK cell: Railway, Amsterdam, ADR 0021). Every regional cell runs the same code and API.
- **Server-side by default:** the browser only talks to FastAPI. It never calls Supabase, Azure or AWS directly, holds no Supabase key, and never gets a direct storage link. Only two things run on the device because they must: drawing the signature on screen, and the offline witness-box search (screen 25).
- **Auth:** the browser posts credentials to FastAPI; FastAPI calls Supabase Auth server-side and sets the session as an `httpOnly`, `Secure`, `SameSite=Strict` cookie that page scripts cannot read. FastAPI keeps the Supabase access and refresh tokens server-side (or encrypted inside the cookie), refreshes them itself, and verifies every token against Supabase's signing keys (JWKS), checking `aud`, `exp`, `sub` and `aal`.
- **CSRF:** because a cookie is sent automatically, every state-changing request also carries a CSRF token (double-submit) and the API only accepts requests from the app's own origin.
- **Sessions:** 30-minute inactivity timeout, maximum session length, sign-in and failure events written to `audit_log`.
- **Step-up:** endpoints marked 🔒 require `aal2` (MFA completed in the last 10 minutes): sign, send, export, delete, retention changes.
- **Access:** every `/cases/{case_id}/…` route calls `require_case_access(action)` (section 10.1, `docs/spec/permissions.md`): the named expert, a case member whose case role allows the action, or an organisation owner/admin for administrative actions. Anyone else gets 404. Supabase row-level security mirrors the check in the database. `GET /cases/{case_id}` returns `allowed_actions` for the signed-in person so screens can hide what they can't do; the server still decides.
- **Concurrency:** every editable resource returns an `ETag`; updates must send `If-Match` and get 412 `stale` if someone else changed it first.
- **Idempotency:** create, send, serve, sign and pay-style requests accept an `Idempotency-Key` header; a repeat within 24 hours returns the first result.
- **Long work:** returns `202 Accepted` + `{job_id}`. Progress comes from `GET /jobs/{job_id}` or a server-sent events stream `GET /jobs/{job_id}/events` (status, step, pct, eta_seconds, step_done and step_total as whole numbers: "page 40 of 900"). No patient text in job rows.
- **Files:** all go through FastAPI. Uploads are sent in 8 MB chunks (`PUT /uploads/{upload_id}/chunks/{n}`) and streamed to S3, so large bundles never sit in memory. Page images, thumbnails and downloads are streamed back by FastAPI after the ownership check, with `Cache-Control: private, no-store`. No signed or public object URLs (rule 4, ADR 0032).
- **AI task IDs** (T-xx) refer to section 6.
- **Errors:** `{error: {code, message}}`. 409 for state conflicts (e.g. editing a locked report; `already_confirmed` and `questions_locked` for questions), 423 for blind-read gating.

### 5.2 Endpoints in journey order

**01 Sign in**

All handled by FastAPI, which calls Supabase Auth server-side. The browser never sees a Supabase token.

| Method | Path | Does | Notes |
|---|---|---|---|
| POST | `/auth/sign-in` | `{email, password, captcha}` → Supabase Auth → sets httpOnly session cookie | Rate-limited; the password alone signs in (`status: signed_in`, `mfa_enrolled`) at `aal1`; the code is asked for at risky actions (ADR 0025) |
| POST | `/auth/mfa/enroll` | Starts TOTP enrolment; returns QR code | First login |
| POST | `/auth/mfa/verify` | `{code}` → session upgraded to `aal2` | Also used for step-up before 🔒 actions |
| POST | `/auth/sign-out` | Revokes Supabase session, clears cookie | |
| POST | `/auth/password/forgot` | `{email}` → Supabase sends reset email via Resend (custom SMTP) | Same response whether or not the email exists |
| POST | `/auth/password/reset` | `{token, new_password}` → leaked-password check → all sessions revoked; clears `must_change_password` | |
| POST | `/auth/password/change` | Signed in: `{current_password, new_password}` → the current one checked (400 `wrong_password`, audited `auth.password_change_failed`) → new password set, `must_change_password` cleared, other devices signed out; audited `auth.password_changed` | CSRF; 422 `same_password`; `no-store`. A person with `must_change_password` gets 403 `password_change_required` on every signed-in route except this, `/auth/session`, `/me`, the MFA steps and sign-out (ADR 0024) |
| GET | `/cell` | Public: `{storage_place}` from the cell's environment, null when unset (sign-in screen) | |
| GET | `/auth/session` | Is the session valid, MFA level, minutes until timeout, `must_change_password` | |
| GET | `/me` | Person record (with the short greeting name from the jurisdiction pack's `professional_titles`, e.g. "Dr Morgan", and when the password was last reset), expert profile (if any), memberships (with how many people are in each organisation) and whether MFA is enrolled | Creates the `people` row and the personal organisation on first call |
| POST | `/me/sessions/revoke-all` | Signs out all devices | 🔒 |

**02 Expert profile**

| Method | Path | Does | Notes |
|---|---|---|---|
| GET / PATCH | `/me/profile` | Name, profession, specialties, registration body and number (options from the packs), timezone, rate, default retention | |
| GET / POST | `/me/roles` | List / add roles with date ranges | |
| PATCH / DELETE | `/me/roles/{role_id}` | Edit / remove a role | |
| GET / POST / DELETE | `/me/training`, `/me/training/{id}` | Training records | |
| POST | `/me/template/file` | Upload the .docx through the API (multipart) | |
| POST | `/me/template` | Register uploaded template → parse styles; optional T-02 mapping | Returns heading map to confirm |
| PATCH | `/me/template/mapping` | Expert confirms heading map | |
| GET | `/new-case/template` | Report template an organisation requires for a new case (`org_policy`), shown locked on S04 | |
| GET / PUT | `/me/declaration` | Declaration text | Locked after first case is served |
| GET | `/jurisdictions` | Jurisdictions available in this region (UK cell: GB-EAW) | |
| GET | `/jurisdictions/{code}` | Pack summary: vocabulary, declarations and statement-of-truth wording, compliance checklist, deadline rules, legal-test text | Read-only; replaces `/statement-of-truth` |
| GET | `/me/signature/image` | Signature preview, streamed by the API | |
| POST | `/me/signature` | Upload the drawn (PNG from the on-screen pad) or photographed signature | Background removed in worker; only image drawing happens in the browser |

**03 Today**

| Method | Path | Does |
|---|---|---|
| GET | `/today` | "Things that need you" (ranked), case cards with stage and progress, reading-time estimates |
| GET | `/me/stats/balance?months=12` | Counts by party role (labels from the pack) |

**04 New case**

| Method | Path | Does | Notes |
|---|---|---|---|
| GET | `/packs` | Pack combinations available in this cell (launch: gb-eaw · clin-neg-breach · general-practice) | |
| POST | `/cases` | Create draft case (jurisdiction, case type, specialty, label, party role, instructing party type and name, due date, optional court track) | Pack versions stamped on the case |
| GET | `/cases/{case_id}/pack` | Merged pack for this case: vocabulary, workflow steps and screens, lanes, question types, deadlines, declarations | Drives the case header and wording |
| GET | `/cases/{case_id}/steps/progress` | One entry per pack workflow step: `done`, `total`, `percent` (null when the step has nothing to count, and for every step while the case is still being set up) and `finished` (the only thing that earns a tick). `questions_with_opinion` is the writing slice's own count (`core/contracts/step_meters.py`); `report_stages` decides `finished` and never changes the numbers. The case's current step on Today and Your cases is the furthest step with work outstanding (`core/stage.py`). A step names its counts in `meters` in `workflow.yaml` (`pages_read`, `questions_confirmed`, `facts_decided`, `questions_with_opinion`, `report_stages`); `facts_decided` counts only facts on pages not set aside and leaves out those the system withdrew (`withdrawn_reason`), which nobody decided; read-only | Shows on each step pill in the case header |
| PATCH | `/cases/{case_id}` | Update case details | |
| POST | `/cases/{case_id}/uploads` | Start an upload `{kind, filename, size, sha256, append?}` → `upload_id`; `append` marks later records | 422 `file_empty` on size 0; the filename refuses control characters; 429 `too_many_uploads` above 20 open or finalizing uploads per person. `Idempotency-Key`: the same key replays |
| PUT | `/uploads/{upload_id}/chunks/{n}` | Send an 8 MB chunk with `X-Chunk-SHA256` (required); FastAPI streams it to S3 | Resumable: missing chunks can be re-sent. `Content-Length` is checked before the body is read and the stream is capped (413 `chunk_too_large`). 422 `chunk_sha_missing`, 422 `chunk_corrupted` (nothing stored), 409 `upload_busy` (another part or a complete holds the lock; retry), 409 `upload_closed` |
| GET | `/uploads/{upload_id}` | The upload's `status`, which chunks have arrived and which are missing, `failure`, `expires_at`, `sha256`, `filename` and `kind` | How the browser follows a 202 and how it resumes; access is re-checked here |
| POST | `/uploads/{upload_id}/cancel` | Give up an open upload | `case.upload`. 200 `{status:"cancelled"}` while `open`; 409 `upload_closed` once finalizing or later. The parts are removed by the daily sweep |
| POST | `/uploads/{upload_id}/complete` | Claim the upload and queue the check that registers the document | Body `{sha256}` (the whole file, required: 422 `file_sha_missing`; 422 `file_hash_mismatch` before any Storage read when it differs from the hash given at start). 409 `chunks_missing` lists the missing chunks. Otherwise **202 `{status:"finalizing"}`**: the upload moves to `finalizing` and a `finalize_upload` worker job re-reads, decrypts and hashes every part, then in one transaction inserts the document, moves the upload to `complete` and publishes `DocumentUploaded(case_id, document_id, appended)`; slice A's subscriber queues the virus scan (`scan_document`) and processing, and if it fails nothing is registered. The browser polls `GET /uploads/{upload_id}`: `complete` carries the document, `open` carries the parts to resend (F44), `failed` carries `failure`. A repeat complete returns the same 202 or, once finished, the same document (200); one carrying a different hash is 409 `file_hash_mismatch`. 409 `upload_closed` on a terminal upload |
| GET | `/cases/{case_id}/documents/{document_id}/file` | Stream the stored file back through FastAPI | `Cache-Control: private, no-store` |
| POST | `/cases/{case_id}/prefill` | T-04 suggest fields from the letter | 202 + job; 409 without a letter |
| GET | `/cases/{case_id}/prefill` | Suggestions with their word ids, whether the letter is still being read, how many were refused | |
| PATCH | `/cases/{case_id}/prefill/{suggestion_id}` | Accept or dismiss one suggestion `{decision}` (once; 409 after) | Records the choice only; the case changes when the expert saves the form |
| PUT | `/cases/{case_id}/oral-instructions` | Save oral instructions text | |
| WS | `/cases/{case_id}/dictation?context=` | Browser streams microphone audio to FastAPI over a WebSocket; FastAPI relays it to Azure Speech (UK South) and streams the text back | Used by every dictation box (T-DICT); no Azure key in the browser; audio not stored |
| POST | `/cases/{case_id}/transcripts` | Save the finished, edited transcript `{context, text, duration}` | |
| POST | `/cases/{case_id}/process` | Start the bundle pipeline (screen 07) | 202 + job |
| GET | `/cases/{case_id}/process` | The case's latest processing job (scan or bundle), for screen 07 to follow, and since when the records are being sorted for the focused review | `{job: null, sort: null}` when nothing has run; `sort`: `{queued_at, started_at?}` while a sort (or its AI read) is under way, times and never an estimate |

**05 Conflicts**

| Method | Path | Does |
|---|---|---|
| GET / PUT | `/cases/{case_id}/conflicts` | Read / save answers; returns generated declaration text, the pack's `coverage_question` and any practice-period warning (coverage of the case period by the expert's roles in the specialty's counted settings: covered/partial/none/unknown); `changed_since_declared` when an answer changed after the latest declaration |
| POST | `/cases/{case_id}/conflicts/declare` | Record the declaration (all questions answered, else 409); drafts the note to every current instructing party |
| POST | `/cases/{case_id}/withdraw` | 🔒 `{reason}` → case `withdrawn`; drafts the note | |

**06 What you've been asked**

| Method | Path | Does | Notes |
|---|---|---|---|
| GET | `/cases/{case_id}/questions` | Questions (each with a `short_title`) + assumptions with LOI highlights | Filled by T-06 during processing |
| GET | `/cases/{case_id}/files` | The case's uploaded files with `page_count` read from the PDF page tree (no OCR; null when unknown) | `case.view_content` |
| PATCH | `/cases/{case_id}/questions/{q_id}` | Confirm / edit wording / change kind | |
| PATCH | `/cases/{case_id}/assumptions/{a_id}` | Confirm / edit | |
| DELETE | `/cases/{case_id}/questions/{question_id}` | Remove a question the expert added (hidden, not erased) | Not one that was in a confirmed set (409 `conflict`) or one with an opinion or range note (409 `question_has_writing`); `If-Match` |
| POST | `/cases/{case_id}/questions/confirm-all` | Lock the question set | Required before writing |
| POST | `/cases/{case_id}/questions/read-again` | Queue `extract_questions` again after a failed reading (202 + job; 409 if nothing is waiting to be read or a reading is under way) | `case.upload` |
| GET | `/cases/{case_id}/focus` | **Planned (decision 0039, flag `focus_filter`).** The issues in play, their words and the current focus version | `case.view_content` |
| GET | `/cases/{case_id}/focus-choice` | **Decision 0039 (amended).** Whether focused review is on for this case, resolved on the server: the flag for the named expert and the choice saved on the case (never the expert's account default, which is for new cases) (`available`, `case_choice`, `account_default`, `on`, `set_by`, `set_at`). The browser reads only `on` (`useFocusOn`). Slice C adds the switch that writes the case's choice | `case.view_content` |
| PUT | `/cases/{case_id}/focus-choice` | **Decision 0039 (amended).** The named expert's choice for this case (`enabled`): switches focused review on or off and returns the same answer as the GET. 404 while the flag is off for them; no step-up. Switching on queues `extract_questions` once for letters read while it was off (the issues step is not recorded as done while off, so those letters still wait for it); switching off deletes nothing | `question.confirm`; named expert only |
| POST | `/cases/{case_id}/focus/find-issues` | Look for issues that were never looked for (`FocusOut.issues_to_find`: focused review is on but the case's own switch, which does this, was not pressed): each confirmed question gives its issue and `extract_questions` is queued once for a letter read without its issues. Answers `found` and `reading`; safe to repeat; the switch is not touched. 404 while focused review is off for the case | `question.confirm`; named expert only |
| POST | `/cases/{case_id}/focus/issues` | Add an issue in the expert's own words | `question.confirm` |
| PATCH | `/cases/{case_id}/focus/issues/{issue_id}` | Confirm, edit or remove an issue (`text_verbatim` of a letter issue is kept) | `question.confirm` |
| POST | `/cases/{case_id}/focus/issues/{issue_id}/terms` | Add a word of the expert's own. 422 `word_too_long` with the `longest` allowed when it is over that | `question.confirm` |
| PATCH | `/cases/{case_id}/focus/terms/{term_id}` | Accept or remove a word | `question.confirm` |
| POST | `/cases/{case_id}/focus/suggest-terms` | T-06c: ask for related words for an issue the pack does not cover (answered at once, 200; flag `focus_ai_terms`; 409 `topic_covered` when the pack has words; `unavailable: true` and no change if the model cannot answer) | `question.confirm` |
| POST | `/cases/{case_id}/focus/confirm` | Write a focus version from the confirmed issues and accepted words, and queue `score_focus`. 409 `no_words` with the numbers of the `issues` that have no accepted word, and nothing recorded, unless the body says `without_words: true`: no word is looked for on such an issue, so the expert is told first (WRONG-015). 409 `no_issues` with no issue, unless the case was confirmed before and has its period (every issue may be taken out: the version then holds none); then 422 `invalid` with no period set (decision 0048; the date of the event does not stand in for it), and nothing is recorded. Body `{seen}`: the `fingerprint` of the `GET /focus` the expert was shown (issues, words with their ticks, dates); 409 `focus_changed`, and nothing recorded, when it is no longer that. The body is required: without it, 422 `invalid`. A new version answers `must_read_before` and `must_read_now`: how many entries had to be read in full before it and how many must be now (none for a first confirm) | `question.confirm`; named expert only |
| PUT | `/cases/{case_id}/focus/index-date` | Set or clear the date of the event the case is about (not in the case's timezone's future; 422 `invalid`); waits for the next confirm | `question.confirm`; named expert only; 404 while `focus_filter` is off |
| PUT | `/cases/{case_id}/focus/period` | **Decision 0048.** Set or change the period the expert reads in full (`start` and `end`, both needed, both included; 422 `invalid` when it ends before it starts or reaches past today in the case's timezone); waits for the next confirm, which freezes it into the version with the pack versions, the rule set and the routes. `GET /cases/{case_id}/focus` returns it as `period` | `question.confirm`; named expert only; 404 while `focus_filter` is off |
| GET | `/cases/{case_id}/focus/core-count?start=&end=` | **Decision 0048, FR-17.** How many entries must be read in full with these dates, before they are confirmed: `total` and its four reasons (`period`, `undated`, `kind`, `source`), `pages_not_listed` (pages whose entries could not be listed, not in `total`) and `all_found` (false while entries are still being found, so the count may go up). Saves nothing. 422 `invalid` for dates `PUT /focus/period` would refuse | `case.view_content`; 404 while `focus_filter` is off |
| POST | `/cases/{case_id}/instructing-party-notes/draft` | Template note (e.g. outside expertise), wording from the pack | Returns text to edit |

**07 Preparing your bundle**

| Method | Path | Does |
|---|---|---|
| GET | `/jobs/{job_id}` | Status, step (split/ocr/sort/duplicates/missing), pct, eta |
| GET | `/jobs/{job_id}/events` | Same, as a live server-sent events stream |
| GET | `/cases/{case_id}/events` | Every job on the case (active, or ended in the last 10 minutes) as one live server-sent events stream: status, step, pct, eta, step_done, step_total, error_code. The browser keeps one per open case. Not counted as activity for the idle sign-out |
| | *(internal worker steps)* | split → T-07a OCR → M9 → T-07b → dates, duplicates, gaps → T-07c → index (M7) → email via Resend; with focused review on: `score_focus` → T-07d (`read_focus_entries`) |

**08 Bundle ready**

| Method | Path | Does |
|---|---|---|
| GET | `/cases/{case_id}/bundle/summary` | Page counts by source, duplicates, unreadable count, missing items, gaps, provenance |
| GET | `/cases/{case_id}/page-states` | ADR 0050: the processing revision number, a count for each page state and each page's number and state (never why a page failed) |
| GET | `/cases/{case_id}/pages/{n}/regions` | ADR 0049: the parts of a page that no fact cites (word ids and a reason code). 423 until the person has read the page, as the facts route |
| GET | `/cases/{case_id}/reading-state` | ADR 0050: counts (pages processed, pages with facts) and each page's state, with whether you checked its whole picture yourself, and (where the case has a confirmed focus) the pages the sorting has not finished with; `enabled: false` while `PIPELINE_PROGRESSIVE_READY` is off |
| GET | `/cases/{case_id}/pages/{n}/review` | ADR 0050: what is open on a page (new facts, conflicts, possible duplicates, incomplete facts, parts to check) and the `result_hash` an action sends back. 423 until read |
| POST | `/cases/{case_id}/pages/{n}/late-facts/acknowledge` | Acknowledge the facts that arrived after you read the page. 423 until read; 409 `changed` |
| POST | `/cases/{case_id}/facts/{fact_id}/resolve` | Settle an incomplete fact, one conflicting part, or a possible duplicate (both facts at once). 423 until read; 409 `changed` |
| POST | `/cases/{case_id}/pages/{n}/regions/{region_id}/disposition` | Record what you found in a part of a page no fact covers. 423 until read; 409 `changed` |
| POST | `/cases/{case_id}/pages/{n}/own-eyes` | Record that you checked the page picture yourself (the server hashes the picture). 423 until read; 409 `changed` |
| GET | `/cases/{case_id}/bundle/sorted` | Pages grouped by the pack's sources, then by the date printed on each page (never from facts); every page keeps its own number; quarantined pages left out |
| GET | `/cases/{case_id}/duplicates` | Pairs to review; thumbnails via `/pages/{page_no}/thumbnail` |
| PATCH | `/cases/{case_id}/pages/{page_id}/duplicate` | Confirm or undo "copy of page X" |
| PUT | `/cases/{case_id}/pages/{page_id}/duplicate` | `{copy_of_page_no}`: set a page aside as a copy of another (named expert confirms; an assistant suggests); 422 if it is its own copy, 409 if the original is itself a copy |
| PATCH | `/cases/{case_id}/documents/{doc_id}` | Edit provenance (how obtained, received date) |
| GET | `/cases/{case_id}/missing-items` | Documents pages mention that the bundle does not hold, with the page that mentions each |
| PATCH | `/cases/{case_id}/missing-items/{item_id}` | Not available (reason), open again, or mark received (a page added later); If-Match |

**08b Ask the instructing party** (pack label: "Ask the solicitor")

| Method | Path | Does | Notes |
|---|---|---|---|
| POST | `/cases/{case_id}/instructing-party-requests/draft` | Build email from open missing items + unreadable pages (+ optional extension line) | Identifiers stripped |
| POST | `/cases/{case_id}/instructing-party-requests` | Log the final text; MVP returns a `mailto:` link | |
| POST | `/cases/{case_id}/instructing-party-requests/{req_id}/send` | Send via Gmail (`gmail.send`) or Microsoft Graph (`Mail.Send`) | Phase 2; 🔒 |
| GET / DELETE | `/me/mail-connection`, `/me/mail-connection/{provider}/oauth-callback` | Connect / disconnect mailbox | Phase 2 |
| POST | `/cases/{case_id}/documents/append` | Register later records (uploaded via `/uploads`); numbered after the last page | Starts pipeline on new pages only |

**09 Reader**

| Method | Path | Does | Notes |
|---|---|---|---|
| GET | `/cases/{case_id}/pages?cursor=&filter=unread|period|source` | Page list for navigation + progress | |
| GET | `/cases/{case_id}/pages/{page_no}` | Source, period-in-question flag and the period itself (start, end), read state | Facts **not** included |
| GET | `/cases/{case_id}/pages/{page_no}/image?size=page\|small` | Page image streamed by the API; `small` is the page strip's picture: the thumbnail the pipeline stored (200 px wide), or, when none is stored, a 240 px copy made from the page image. The full picture writes a receipt first (503 without one) and names its version in `ETag` and `X-Avodeck-Page-Version` | `no-store` |
| PUT | `/cases/{case_id}/pages/{page_no}/turn` | `{degrees: 0\|90\|180\|270}` clockwise: how the page is shown for reading (`page_turns`); no reading again, words and facts unchanged; answers the page | B; `page.rotate` |
| POST | `/cases/{case_id}/pages/{page_no}/clips` | `{region: {x0,y0,x1,y1}, label?, turn?}` (fractions 0 to 1 of the page as shown, at least 2% each way; label up to 120; `turn` is 0, 90, 180 or 270, the turn the page was shown in where the box was drawn, else the page's saved turn): cuts and keeps the clip, stored as its `rotation`; 201 with the clip (`id, page_no, region, rotation, label, width_px, height_px, sha256, created_by, created_at, removed_at`); 422 for a bad box or a `turn` other than those four, 409 with no picture to cut from, 503 if it cannot be stored | B; `page.read` |
| GET | `/cases/{case_id}/clips` | The case's clips, newest first, no picture bytes; `?include_removed=true` adds removed ones | B; `case.view_content` |
| GET | `/cases/{case_id}/clips/{clip_id}/image` | The clip's JPEG streamed by the API (`Cache-Control: private, no-store`), also for a removed clip; fails closed with 404 `not_found` when the key is missing or destroyed, the picture cannot be read or opened, or its sha256 is not the one recorded | B; `case.view_content` |
| PATCH | `/cases/{case_id}/clips/{clip_id}` | `{label}`: the name only; answers the clip | B; `page.read` |
| DELETE | `/cases/{case_id}/clips/{clip_id}` | Sets `removed_at` (204; again is still 204; 404 only if there is no such clip); the picture stays | B; `page.read` |
| POST | `/cases/{case_id}/search` | `{q}` (2+ letters or numbers, up to 100 characters): finds the words in the words read from the pages (expert corrections count), never in suggestions or facts; answers page numbers, hit counts and places, no page text; searching is not reading | B; `case.view_content` |
| PUT | `/cases/{case_id}/pages/{page_no}/my-note` | `{bookmarked, note}` (note up to 2,000 characters): the person's own bookmark and private note on the page (`page_notes`); both cleared removes it; not reading | B; `page.read` |
| GET | `/cases/{case_id}/my-notes` | The person's own bookmarks and notes, in page order | B; `page.read` |
| GET | `/cases/{case_id}/pages/{page_no}/thumbnail` | Small image streamed by the API | |
| POST | `/cases/{case_id}/pages/{page_no}/read` | Record read `{dwell_seconds, source_version_id}` → appends to hash-chained log. 422 for a version that is not this page's, 409 `not_shown` for one never sent to the caller, `page_changed: true` when it has been superseded | Unlocks suggestions |
| GET | `/cases/{case_id}/entries?pile=&cursor=` | **Planned (decision 0039, flag `focus_filter`).** The record entries in one pile (match, possible, always, unreadable, none), with counts per pile and the matched word ids and the term that matched; no facts, no text of the page | `page.read`; 404 if no focus version |
| POST | `/cases/{case_id}/entries/{entry_id}/read` | Record every page of the entry's span as read through the existing page read log (one action per entry; each page still gets its own `page_reads` row) | `page.read`; unlocks the facts of those pages (rule 3) |
| GET | `/cases/{case_id}/focus/spot-check` | The sample drawn from the not-matched pile for the current focus version (drawn once, seeded) | `focus.spot_check` |
| PATCH | `/cases/{case_id}/focus/spot-check/{item_id}` | Mark an item relevant or not relevant; relevant may add a word, which makes a new focus version and re-scores | `focus.spot_check`; named expert only |
| GET | `/cases/{case_id}/pages/{page_no}/facts` | Suggested + verified facts with bounding boxes | **423** until the asker has read the picture the page's current words came from (10.3) |
| GET | `/cases/{case_id}/pages/{page_no}/words` | The page's words (`word_id`, text, box as a share of the page; null for typed words), for choosing the words a changed fact cites, and `reading` (the page as one text, the expert's corrections in place) to start a type-out from | **423** until the page is read; `private, no-store` |
| POST | `/cases/{case_id}/facts/{fact_id}/verify` | `{action: correct|not_right|edit, new_value?, word_ids?, reason?, fields?, event_date?, corrected_words?}` | If-Match; append-only history; edit must be in the cited words (422 `invalid`), with `corrected_words {word_ids, text}` in place of the computer's reading of those words (decision 0018); a "Please check" change needs chosen words (422 `words_needed`); `fields` only the pack kind's fields and types (422 `invalid_fields`) |
| POST | `/cases/{case_id}/facts/{fact_id}/undo` | Undo a check: the fact goes back to suggested (decision 0042). Undo "not right": it goes back to what it was before (0240) | If-Match; named expert only; a check: 409 once an opinion, citation, point or flag rests on it; "not right": 409 when the system withdrew it |
| POST | `/cases/{case_id}/pages/{n}/facts/check` | Check several facts on one page together (bulk check) | Named expert only; the page is read first (423) |
| POST / DELETE | `/cases/{case_id}/facts/{fact_id}/flag-point` | Send to Points against, or take it back | Checked facts only (409); E reads `core/contracts/fact_flags.py` |
| POST | `/cases/{case_id}/facts/{fact_id}/move` | `{to_page_no, word_ids}`: move a fact to the clearer copy of its page | If-Match; other pages 409; clearer copy read first (423) |
| GET | `/cases/{case_id}/progress` | Pages read / total, time estimate | |
| GET | `/cases/{case_id}/entries` | `?list=to_read\|other&cursor&limit`: with flag `focus_filter`, the entries in the order they are read, with `counts` (`to_read`, `other`) and `status`. To read is what has an open obligation (`core/contracts/review_obligations`), in bundle order; every other entry is in the other list by `sort_order` (the pack's `priority_levels`, 1 to 5), then bundle order. A page owed with no entry is listed with its own page id as `id`, and `/entries/{id}/read` takes it, so nothing says before the read that it has none. Until the person asking has read the page's current picture an entry is only `id`, `first_page`, `section_position` (its page's place in its document), `list`, `sort_order` (1 for every entry to read) and `read` (rule 3, seventh review C.1); after it, also `kind`, `event_date`, `date_basis`, `matched`, `raises`, `obligations` (origin, label), `issues` (evidence by issue), `grades` (with the words graded) and `processing_state`, and `read_again: true` (only then, for the named expert) when their earlier read did not count for the page's picture and it is still to be read. No filter picks entries by why they are listed. `checking: true` while the pages are not all reconciled, `updating: true` while the same version is sorted again, `unticked_for_you` when above zero (each only then). `?entry_id=` gives that entry alone, under the same lock | B; `case.view_content`; 404 unless focused review is on for the case (flag and choice) |
| GET | `/cases/{case_id}/entries/next` | `?after={entry_id}`: the next entry this person has not read (for the named expert, or still has to read: `read_again`), as `{status, entry}`, going on from `after` in the order the lists are sent in. Being unread, it has only the fields of an unread entry. No `entry` means every entry is read only when `status` is `ready` or `partial` | B; `case.view_content`; 404 unless focused review is on for the case (flag and choice) |
| GET | `/cases/{case_id}/reading-left` | What is left before sign-off (seventh review C.3): `read_by_origin` (pages read that were owed, counted by `core`, `processing_exception`, `ai_positive`), `open_pages` (numbers only, never the origin or issue of a page not read), `checking` when the pages are not all reconciled | B; `case.view_content`; 404 unless focused review is on for the case (flag and choice) |
| GET | `/cases/{case_id}/focus/searches` | How each search the current focus version froze went: `ran`, `partial`, `failed`, `nothing` (the version froze it and it had nothing to look for), `off` (the version did not freeze it), or `not_finished` while it has no run record. No count of what a search found or of what a new sort moved: it could say why an unread page is listed (seventh review C.1). Empty before a focus is confirmed and for a version sorted under the old rules (decision 0048) | B; `case.view_content`; 404 unless focused review is on for the case (flag and choice) |
| POST | `/cases/{case_id}/entries/{entry_id}/read` | `{dwell_seconds}`: records the entry's page in the page read log, exactly as "Mark as read" (the 423 on facts opens the same way); reading again adds nothing; a page lost to the parser 409; a set-aside (quarantined) page 404; 409 `not_seen` until the page's full-size picture was sent to this person; logged with `via = 'entry'`, one row however many taps | B; `page.read`; focused review on for the case (flag and choice) |
| GET / POST | `/cases/{case_id}/focus/spot-check` | The spot check of the not matched pile: read the draw, or make it (a hundred entries, or the whole pile when smaller, never one of the must-read core; seeded; kept for the focus version so asking again shows the same ones). `?cursor&limit` shows it in parts (`next_cursor`), with `answered_count` for the whole draw and `waiting_words`, and says `sample_size`, the most entries the check takes (the screen says this number). Making it is 409 `not_ready` until the sort has finished and every search the version froze has a run record. A draw made under the old five keeps its size and is not reopened (decision 0048) (the view carries `intended_size` and `drawn_size` once drawn, so a check cut short by set-aside pages is visible) | B; GET `case.view_content`, POST `focus.spot_check` (named expert); focused review on for the case (flag and choice) |
| PUT | `/cases/{case_id}/focus/spot-check/answers/{entry_id}` | `{answer: relevant|not_relevant}` for a drawn entry; the same answer again is kept, a different one 409; `relevant` offers to add a word; takes `?cursor&limit` as the view does | B; `focus.spot_check`; focused review on for the case (flag and choice) |
| POST | `/cases/{case_id}/focus/spot-check/add-word` | `{term}`: keeps the word with the check and returns `{focus_version, waiting_words}`; nothing is sorted yet. At most 60 characters, as set-up takes (422 `invalid`). 404 with no draw; 409 `conflict` once the check's words were added; 503 `not_available` when nothing is registered as `reader.add_focus_word` (`app/main.py` registers setup's `add_focus_words`) | B; `focus.spot_check`; focused review on for the case (flag and choice) |
| POST | `/cases/{case_id}/focus/spot-check/apply-words` | Body `{seen}` (required): the `fingerprint` of the `GET /focus` the expert was shown; 409 `focus_changed`, and the words go on waiting, when the issues, ticked words or dates are no longer that. Hands every waiting word to the setup slice in one call, which adds each to every issue not removed as the expert's own ticked word and confirms, with any other change waiting: one new focus version, one sort, and one fresh draw to make. The finished check stays on record. 409 `not_finished` while an entry has no answer, `no_words` with none waiting, `conflict` when already done; 422 `invalid` with no period set (as `focus/confirm`; the words go on waiting); 503 `not_available` as above | B; `focus.spot_check`; focused review on for the case (flag and choice) |

**10 Pages we couldn't read**

| Method | Path | Does | Notes |
|---|---|---|---|
| GET | `/cases/{case_id}/pages/unreadable` | Queue with done count (done: typed out, marked nothing relevant, set aside as a copy, or clearer copy asked for or added); each page says `is_copy` and `has_clearer_copy` | |
| PUT | `/cases/{case_id}/pages/{page_no}/transcription` | `{text, relevance?}`: save expert's text; counts as read; re-runs T-07b on it through `extract_page_text` (core/contracts/pipeline.py) | 202 + job; 503 while A's entry point is missing |
| GET | `/cases/{case_id}/pages/{page_no}/second-reading` | T-10 comparison | Only after a transcription exists, or on request |
| PATCH | `/cases/{case_id}/pages/{page_no}` | `{relevance?, needs_clearer_copy?}`; `relevance` is `relevant`, `background` or `nothing` (nothing relevant on this page) | Clearer-copy pages feed 08b; copies are set aside with A's `PATCH …/pages/{page_id}/duplicate` |

**11 Timeline**

| Method | Path | Does |
|---|---|---|
| GET | `/cases/{case_id}/timeline?from=&to=&status=&question_id=&only=&as_seen_on=&limit=&cursor=` | Events by lane with verification status and links; filters run in SQL; with `limit` (1-500) a page at a time in date order and `next_cursor`. A fixed number of statements whatever the case holds, and no statement goes through the links or the things to look at again for every entry (`api/tests/http/test_understand_timeline_speed.py`) |
| GET | `/cases/{case_id}/timeline/overview?as_seen_on=` | The ribbon: the whole record counted per lane per month, with pins for things to look at and question links |
| GET | `/cases/{case_id}/fact-links?status=` | Fact–question links (`stale` when the fact was rejected) |
| POST | `/cases/{case_id}/fact-links/suggest` | Run T-11 (202 + job) |
| PATCH | `/cases/{case_id}/fact-links/{link_id}` | Confirm / reject suggested link |
| POST | `/cases/{case_id}/fact-links` | Add a link by hand (checked facts only) |

**12 One consultation, as the clinician saw it**

| Method | Path | Does |
|---|---|---|
| GET | `/cases/{case_id}/consultations/{fact_id}?as_seen=true` | The entry, what was available on that date, what wasn't, later notes (hidden), guidance in force |
| PATCH | `/cases/{case_id}/facts/{fact_id}/availability` | Expert overrides availability `{available_at | unknown, reason}` |
| GET | `/cases/{case_id}/consultations/{fact_id}/later-notes` | Later entries of the same kind, without their words |
| PUT | `/cases/{case_id}/consultations/{fact_id}/note` | Expert's note |
| GET | `/guidelines/in-force?code=&date=&case_id=` | Version label + link from the curated table for the case's jurisdiction and specialty |

**13 Things to look at**

| Method | Path | Does |
|---|---|---|
| GET | `/cases/{case_id}/findings` | Findings with evidence pages and decisions |
| PATCH | `/cases/{case_id}/findings/{finding_id}` | `{decision, reason}` |
| GET / PATCH | `/me/checks` | Checks on/off and "gentle" (applies to new runs) |
| POST | `/cases/{case_id}/findings/rerun` | Re-run checks after config change (202 + job) |
| POST | `/me/checks/custom` | Add custom rule (rule JSON; T-13b later) |

**14 Points against**

| Method | Path | Does |
|---|---|---|
| GET | `/cases/{case_id}/questions/{q_id}/points` | Facts by side + unused relevant facts + accounts that differ |
| POST | `/cases/{case_id}/questions/{q_id}/points` | Add an unused citable fact as a point (starts accepted) |
| POST | `/cases/{case_id}/points/from-fact` | Link a checked fact to a question and add it as a point, in one step |
| POST | `/cases/{case_id}/questions/{q_id}/points/suggest` | T-14a / T-14b (202 + job) |
| PATCH | `/cases/{case_id}/points/{point_id}` | Move side / accept / remove |
| PATCH | `/cases/{case_id}/relevant-facts/{relevant_id}` | Dismiss a fact T-14b suggested |
| PUT | `/cases/{case_id}/questions/{q_id}/range-note` | "What other {clinicians} might reasonably do" (wording from the pack) |
| POST | `/cases/{case_id}/witness-statements/{doc_id}/compare` | T-14c (202 + job) |
| PATCH | `/cases/{case_id}/witness-claims/{claim_id}` | Confirm / own verdict (edited) / dismiss |

**15 Your opinion**

| Method | Path | Does | Notes |
|---|---|---|---|
| GET | `/cases/{case_id}/questions/{q_id}/workspace` | Verified facts as chips, guidance in force across the dates the question is about, points summary, current text | `guidance_dates` (`{start, end, source}`) says which dates and where they came from: the period confirmed for the issues, else the case's own period, plus the dates in the question; else the question's wording, the confirmed date of the event, and last the date of one entry. `guidance_on` is the first day |
| PUT | `/cases/{case_id}/questions/{q_id}/opinion` | Save text, citation objects, `clip_refs`, view, provisional flag; 409 `clip_markers` (with `reason` and `marker` of the first problem, and `problems`, every one as `{code, marker}`) or `clip_unknown` (with `clip`, its place in the list) | Autosave |
| POST | `/cases/{case_id}/questions/{q_id}/opinion/lint` | T-15a | Real-time, <2 s |
| PATCH | `/cases/{case_id}/lint-issues/{issue_id}` | Dismiss with reason | |

**16 Your report**

| Method | Path | Does | Notes |
|---|---|---|---|
| POST | `/cases/{case_id}/report/build` | Assemble draft in the expert's template | 202 + job → new `report_versions` row |
| GET | `/cases/{case_id}/report` | Latest draft: sections, compliance checklist (from the jurisdiction pack), page count | |
| GET | `/cases/{case_id}/report/preview/{page}` | Rendered report page image, streamed by the API | |
| GET | `/cases/{case_id}/report/paragraphs` | The latest built report's paragraphs as plain text, optionally for one `section`; read-only, no AI | |
| PATCH | `/cases/{case_id}/report/settings` | Citation style: page / paragraph | Triggers rebuild |
| POST | `/cases/{case_id}/report/word-import` | Upload the edited Word file through the API; returns differences and flags | Phase 2 |
| GET | `/cases/{case_id}/report/methodology` | Generated "how you used Avodeck" appendix | |

**17 Final check**

| Method | Path | Does |
|---|---|---|
| POST | `/cases/{case_id}/report/final-check` | Run 28 checks (26 code + T-17) → `final_check_runs`; `?build=true` first makes a new draft, only if the report would now print something else |
| GET | `/cases/{case_id}/report/final-check/latest` | Results with "fix it" targets; `new_draft_no` names a draft made by a check that no finished check has reported yet; outcomes `passed`, `failed`, `not_run` and `warning` (a warning is listed apart in `warned` and never blocks signing); with `PIPELINE_PROGRESSIVE_READY` on and the case processed progressively, `processing` lists what is still open (code, count, page numbers) and `ready` is false while anything is |
| POST | `/cases/{case_id}/spot-checks` | Send 10 random cited facts to a colleague (expiring link + email code) |
| GET / POST | `/spot-checks/{token}`, `/spot-checks/{token}/responses` | Colleague's view (code in `X-Spot-Check-Code`) and answers (no login; public and token-gated: the link token and emailed code hashes are the gate, no `require_case_access`; every outcome is 200 with `status` `ok`, `bad_code`, `locked`, `expired` or `unknown`, answers also `already` or `invalid`, and a wrong code commits its count; page crops only) |

**18 Sign and send**

| Method | Path | Does | Notes |
|---|---|---|---|
| POST | `/cases/{case_id}/report/sign` | Apply signature + full name, confirm the pack's declarations, lock, hash | 🔒 409 `final_check_needed` if the final check has not passed or what was reviewed changed since it, 409 `citation_problems` if a citation no longer stands. With `PIPELINE_PROGRESSIVE_READY` on and the case processed progressively, also 409 `processing_changed` (the pages are not as the final check saw them) or `not_signable` (something is open); the manifest is stored with the version |
| GET | `/cases/{case_id}/report/versions/{v}/download?format=docx|pdf` | File streamed by the API | Logged in `audit_log` |
| POST | `/cases/{case_id}/report/versions/{v}/serve` | Mark served `{served_on, sent_via}`; creates deadlines | 🔒 |

**18b Time and invoice**

| Method | Path | Does |
|---|---|---|
| POST | `/cases/{case_id}/time/heartbeat` | `{stage}` every 30 s while active (idle ignored) |
| GET | `/cases/{case_id}/time` | Totals by stage vs estimate |
| PATCH | `/cases/{case_id}/time/adjust` | Expert adjustment (audited) |
| POST | `/cases/{case_id}/time/estimates` | Time estimate per workflow step (new rows; audited) |
| POST | `/cases/{case_id}/invoices` | Generate invoice PDF |
| POST | `/cases/{case_id}/invoices/{inv_id}/send` | Email to the instructing party via Resend (attachment, no clinical content); currency and tax from the expert and pack |

**19 After serving**

| Method | Path | Does |
|---|---|---|
| GET | `/cases/{case_id}/deadlines` | Timeline of steps and dates |
| POST / PATCH | `/cases/{case_id}/deadlines`, `/cases/{case_id}/deadlines/{id}` | Add from court directions / mark done |
| GET | `/cases/{case_id}/report/served` | Locked version |

**20 Questions from the other side** (written questions; pack label "Part 35 questions")

| Method | Path | Does | Notes |
|---|---|---|---|
| POST | `/cases/{case_id}/written-questions/import` | Register uploaded questions document → T-20a, T-20b | 202 + job |
| GET | `/cases/{case_id}/written-questions` | Questions with kind, linked paragraphs, countdown | |
| PATCH | `/cases/{case_id}/written-questions/{q_id}` | Confirm / answer text with citations | |
| POST | `/cases/{case_id}/written-questions/{q_id}/tell-instructing-party` | Draft note for out-of-scope question | |
| POST | `/cases/{case_id}/written-questions/answers/sign` | Lock and sign the answers document | 🔒 uses 18 flow |

**21 New records and the other expert's report**

| Method | Path | Does |
|---|---|---|
| POST | `/cases/{case_id}/documents/append` | New pages (as 08b) → pipeline + T-21a |
| GET | `/cases/{case_id}/new-since-served` | New pages, which may matter (shown only on pages the expert has read) |
| POST | `/cases/{case_id}/new-since-served/check` | Look for new pages that may matter → T-21a (202 + job) |
| POST | `/cases/{case_id}/opposing-reports` | Register report → T-21b, T-21c, T-21d (202 + job) |
| GET | `/cases/{case_id}/opposing-reports/{doc_id}` | Claims with status and evidence; positions side by side |
| PATCH | `/cases/{case_id}/opposing-claims/{claim_id}` | Expert confirms / dismisses discrepancy |

**21b Correct or update your report**

| Method | Path | Does | Notes |
|---|---|---|---|
| POST | `/cases/{case_id}/report-changes` | `{kind, paragraph_id, new_text, reason}` → T-21e dependencies | |
| GET | `/cases/{case_id}/report-changes` | Open changes and the supplementary draft they belong to; once signed it carries `signed_by` (the named expert) and `signed_on` (court day) | |
| GET | `/cases/{case_id}/after-serving/steps` | Experts' discussions and the latest trial pack's state for the S19 timeline (read from slice I through `core/contracts/trial_steps`) | |
| GET / PATCH | `/cases/{case_id}/report-changes/{change_id}` | Review dependent paragraphs, edit | |
| POST | `/cases/{case_id}/report-changes/supplementary` | Build supplementary report from open changes | 202 + job |
| POST | `/cases/{case_id}/report/versions/{v}/sign` | Sign and lock the supplementary report | 🔒 |

**22 Expert meeting** (pack label "Joint statement")

| Method | Path | Does | Notes |
|---|---|---|---|
| POST | `/cases/{case_id}/expert-meetings` | Create `{type, other_expert_name, discussion_on}`; deadlines from the pack's meeting rules | |
| GET | `/cases/{case_id}/expert-meetings` | The case's meetings | |
| GET | `/cases/{case_id}/expert-meetings/types` | Meeting types and their wording from the pack | |
| POST | `/cases/{case_id}/expert-meetings/{meeting_id}/agenda` | Register agenda → T-22a, T-22b | 202 + job |
| GET | `/cases/{case_id}/expert-meetings/{meeting_id}` | Items with positions, agreement, deviation warnings | |
| PATCH | `/cases/{case_id}/agenda-items/{item_id}` | Positions, agreed, reason → T-22c | |
| POST | `/cases/{case_id}/expert-meetings/{meeting_id}/prepare` | Build document with standard declarations | |
| POST | `/cases/{case_id}/expert-meetings/{meeting_id}/send-for-signature` | Dropbox Sign envelope to both experts (MVP: download for counterpart signing) | 🔒 Phase 3 |
| POST | `/webhooks/esign` | Provider callback → status signed, store certificate + hash | Signature-verified webhook |

**23 Court bundle page numbers** (pack label "Trial page numbers")

| Method | Path | Does |
|---|---|---|
| POST | `/cases/{case_id}/court-bundles` | Register the court bundle → T-23 OCR + matching (202 + job) |
| GET | `/cases/{case_id}/concordance?status=low|missing|all` | Old page → trial page with scores; missing pages |
| PATCH | `/cases/{case_id}/concordance/{row_id}` | Confirm or correct a match |
| GET | `/cases/{case_id}/concordance/export?format=pdf|csv` | Print table (🔒 export) |
| POST | `/cases/{case_id}/concordance/tell-instructing-party` | Draft note listing missing pages |

**24 Trial pack**

| Method | Path | Does |
|---|---|---|
| POST | `/cases/{case_id}/trial-pack/check-new` | T-24 nothing-new check on notes; sentences found in nothing served are kept (note_id) |
| GET | `/cases/{case_id}/trial-pack/notes` | Kept sentences and the choice made about each |
| PUT | `/cases/{case_id}/trial-pack/notes/{note_id}` | Choose to tell the instructing party or leave the sentence out |
| PUT | `/cases/{case_id}/readiness-replies/{question_no}` | The expert's reply to a readiness question |
| PUT | `/cases/{case_id}/trial-pack/settings` | Sections to include |
| GET | `/cases/{case_id}/trial-pack/settings` | Sections chosen so far |
| GET | `/cases/{case_id}/trial-pack/preview` | Pages each section adds when printed on its own, and the readiness sheets (one per agenda question, each with its page in the printed pack), with the case label for the sheet footer |
| POST | `/cases/{case_id}/trial-pack` | Build large-print PDF (202 + job) |
| GET | `/cases/{case_id}/trial-pack/latest` | Preview pages |
| GET | `/cases/{case_id}/trial-pack/latest/download` | PDF streamed by the API (🔒 export) |

**25 In the witness box**

| Method | Path | Does | Notes |
|---|---|---|---|
| POST | `/cases/{case_id}/offline-packages` | Build encrypted package `{device_label, expires_at}` | 🔒 |
| GET | `/cases/{case_id}/offline-packages` and `/{pkg_id}` | This case's copies and their state | |
| GET | `/cases/{case_id}/offline-packages/{pkg_id}/status` | The copy's status only, no case content and no step-up; the witness box wipes its copy on revoked, expired or 404 | |
| GET | `/cases/{case_id}/offline-packages/{pkg_id}/download` | Encrypted package streamed once by the API | 🔒 |
| DELETE | `/cases/{case_id}/offline-packages/{pkg_id}` | Revoke (the device wipes its copy at the next online status check) | 🔒 |
| | *(on device, the one unavoidable exception)* | Search runs locally in the browser (SQLite-WASM FTS5) because courtrooms may have no connection; package encrypted, read-only, auto-expires | |

**26 Close the case**

| Method | Path | Does | Notes |
|---|---|---|---|
| GET | `/cases/{case_id}/close` | What screen 26 shows: status, `settled_at`, retention policy, `delete_after`, the pack's retention years, holds, whether deletion has started | |
| POST | `/cases/{case_id}/settle` | Mark settled (no body; the database sets `settled_at`) | |
| POST | `/cases/{case_id}/export` | ZIP of the chosen file kinds (`files`: reports, method, reads, invoice; all if left out) with hashes and manifest (202 + job) | 🔒 |
| GET | `/cases/{case_id}/export/files` | The file kinds an export can hold, with counts and which are ticked by default | |
| GET | `/cases/{case_id}/export/{job_id}/download` | ZIP streamed once by the API | 🔒 |
| PUT | `/cases/{case_id}/retention` | `{policy: delete_now|keep_default|return_then_delete}` → sets `delete_after` (years from the pack) | 🔒 |
| POST | `/cases/{case_id}/archive`, `/cases/{case_id}/reopen` | Archive / reopen | |
| GET | `/cases/{case_id}/deletion-certificate` | The certificate (JSON: counts, hashes, log chain heads, dates, recipient role codes) once deleted; a PDF rendering waits for a PDF library | |
| | *(scheduled job, daily)* | Finds `delete_after <= today` → deletes Storage objects, rows, embeddings, OCR files, packages; destroys case key; writes certificate; emails expert + instructing party | |

### 5.3 Internal and system endpoints

| Method | Path | Does | Notes |
|---|---|---|---|
| GET | `/health` | Liveness for App Platform | |
| POST | `/webhooks/stripe` | Subscription and payment events | Signature-verified |
| POST | `/webhooks/esign` | E-signature status | Signature-verified |
| GET | `/jobs/{job_id}` | Job status | Anyone who can see the job's case (`case.view_metadata`), else 404 |
| | *Scheduled jobs (App Platform or pg_cron)* | Deadline reminders (daily), deletion run (daily), offline package expiry, guideline table review reminder (quarterly) | Call FastAPI with a service token |
| | *Worker queue (Postgres)* | `process_bundle`, `process_pages`, `suggest_points`, `compare_witness_statement`, `build_report`, `final_check`, `verify_opposing`, `match_trial_bundle`, `build_trial_pack`, `export_case`, `delete_case` | Idempotent per page/step |

### 5.4 Endpoints for accounts, organisations and the behaviour rules

The rules in section 10 need these routes. Owner = the slice that builds them. All `/cases/{case_id}/…` routes go through `require_case_access(action)`; the action name is in `docs/spec/permissions.md`.

**Account and security (foundation)**

| Method | Path | Does | Notes |
|---|---|---|---|
| GET | `/me/sessions` | Devices the person is signed in on | |
| DELETE | `/me/sessions/{session_id}` | Sign out one device | |
| GET | `/auth/mfa/recovery-codes` | How many backup codes are unused (`remaining` of `total`), never the codes | signed in |
| POST | `/auth/mfa/recovery-codes` | Make 10 new one-time recovery codes (old ones stop working) | 🔒 shown once |
| POST | `/auth/mfa/recover` | `{email, password, code}` signs in with a recovery code, removes the old authenticator and asks to re-enrol MFA | Rate-limited |
| POST | `/me/email-change` | Start an email change; confirmation sent to old and new address | 🔒 |
| POST | `/me/email-change/confirm` | `{token}` from each address; changes once both confirm | |
| GET / PUT | `/me/notification-preferences` | Per organisation: in-app, email, digest, muted kinds | |
| GET / PUT | `/me/focus-default` | **Decision 0039 (amended).** The person's own default for focused review in their new cases (`available`, `enabled`). The PUT answers 404 while the flag `focus_filter` is off for them. No step-up | |
| GET | `/notifications` | The person's notifications across all organisations | `?unread=true` |
| POST | `/notifications/{notification_id}/read` | Mark read | |
| GET | `/feature-flags` | Flags that apply to this person (server-evaluated) | |

**Organisations and accounts (slice O)**

| Method | Path | Does | Notes |
|---|---|---|---|
| GET / POST | `/organisations` | Organisations I belong to; create a team | Creator becomes owner |
| GET / PATCH | `/organisations/{org_id}` | Name, region, policy | Owner/admin |
| PUT | `/organisations/{org_id}/policy` | Required template, retention limits | Owner, 🔒 |
| GET | `/organisations/{org_id}/members` | Members with role and dates | |
| PATCH / DELETE | `/organisations/{org_id}/members/{membership_id}` | Change role; end membership | Owner/admin, 🔒; last owner cannot leave |
| GET / POST | `/organisations/{org_id}/invites` | List and send invites | Owner/admin, 🔒 |
| DELETE | `/organisations/{org_id}/invites/{invite_id}` | Cancel an invite | |
| POST | `/invites/{token}/accept` | Accept; creates the membership | Signed in as the invited email |
| POST | `/organisations/{org_id}/leave` | Leave; named-expert access to named cases kept | |
| POST | `/organisations/{org_id}/close` | Close once no open cases remain | Owner, 🔒 |
| GET / PUT | `/organisations/{org_id}/billing-profile`, `/me/billing-profile` | Invoice issuer details | 🔒 for tax number |
| PUT, GET / PUT | `/me/billing-profile/bank-details`, `/organisations/{org_id}/billing-profile/bank-details` | Bank details for the invoice's "How to pay" box (organisation: owner or admin only) | 🔒 |
| POST | `/cases/{case_id}/named-expert` | Change the named expert (before serving only) | Owner/admin, 🔒; 409 after serving |
| POST | `/cases/{case_id}/replacement` | After serving: a new case for the replacement expert, linked `replaces`, recording whether the instructing party consented to the bundle being copied (nothing is copied yet) | Owner/admin, 🔒; 409 `not_served` before serving |
| GET | `/cases/{case_id}/named-expert/candidates` | Who may become the named expert, and whether the case was served | Owner/admin |
| GET / PUT | `/me/custodian` | Whether a records custodian is set (and their name); name one | 🔒 to name |
| GET | `/me/close` | The cases closing would delete, with their export status | |
| POST | `/me/close` | Close account after export; served cases kept read-only | 🔒 |
| POST | `/cases/{case_id}/support-access` | Named expert grants support 24-hour access to one case | 🔒; shown on the case |
| DELETE | `/cases/{case_id}/support-access/{grant_id}` | Revoke | |
| GET | `/cases/{case_id}/support-access` | The case's support grants and whether each is active now | Anyone who can see the case |
| GET | `/support/cases?q=` | Support console: find cases by id or named expert's email; metadata only | Support staff, MFA completed in this session (ADR 0020, 0025) |
| GET | `/support/cases/{case_id}` | Support console: one case's metadata and grants, and where it is stuck (jobs, pages, suggestions, questions, report, close, offline copies, named expert changes, deadlines) in counts and codes only; the look is audited on the case | Support staff, as above |
| GET | `/support/people?q=` | Support console: an account found by its sign-in email: closed or not, MFA set up, locked out until, backup codes left, last MFA, an email change waiting, custodian named, the cases that stop it closing; never a name, an email or a date of birth; audited as `support.person_looked_up` | Support staff, as above |
| GET | `/support/organisations/{organisation_id}` | Support console: a practice or team's members (role and dates), invites (state and dates, never the token or email), owners, open cases and named expert changes; audited as `support.org_looked_up` | Support staff, as above |
| GET | `/support/cell/status` | Support console: dictation and key service set up in this cell, the worker's last heartbeat, work waiting and work paused | Support staff, as above |
| POST | `/support/custody-transfers` | Record that a served case's records pass, read-only, to the expert's named records custodian or to the case's team organisation, with a note of the evidence seen | Support staff, as above; flag `support_custody_transfer`; **(legal check)** |
| GET | `/support/accounts` | Accounts support created, with `invited` / `active` | Support staff, MFA completed in this session (ADR 0020, 0025) |
| POST | `/support/accounts` | Create an account for a new person `{full_name, email}` (any other field 422; support adds nobody to a team): Supabase Auth login with a temporary password made by FastAPI (ADR 0024), `people` row (`must_change_password`) and own practice, and, when the cell has mail, after commit the set-password email (`account.created`: the link and that it lasts 1 hour, never the password); answers the account with `temporary_password` once (`no-store`; a repeat with the same key answers `temporary_password: null`, `password_shown: true`); any failure after the login is made deletes it; `Idempotency-Key` required | Support staff (no fresh MFA, ADR 0023); 409 `conflict` for an email that already has an account, 422 `invalid_email` for one Auth will not take; 429 `too_many_attempts` after 20 an hour, refused attempts counted (audited `support.account_refused`, a transaction of its own) and creates queued on the staff member's lock; audited `support.account_created` |
| POST | `/support/accounts/{account_id}/temporary-password` | New temporary password, shown once like the first, for an account still `invited`; the old one stops working and the person is signed out everywhere; no email | Support staff; `Idempotency-Key`; 429 `sent_recently` within a minute; 409 once `active`; audited `support.account_password_renewed` |
| POST | `/support/bug-reports` | Support console: a staff bug report or feature request `{kind ("bug" default or "feature"), message, page, app, screenshots, no_patient_data}` with an `Idempotency-Key`, passed to the triage relay (`TRIAGE_WEBHOOK_URL`, `TRIAGE_WEBHOOK_SECRET`; neither stored here). The message is scrubbed, the page cut to its path without ids; at most 3 PNG, JPEG or WebP screenshots of 2 MB, only with `no_patient_data` true (422 `screenshots_need_confirmation`, `invalid_screenshot`); 502 `bug_report_not_sent`; a body over 9 MB is 413 `body_too_large`. The relay report id is the same for one person's retries under one key. No relay address set: accepted, nothing sent | Support staff, MFA completed in this session |
| POST | `/support/jobs/{job_id}/resume` | Put a paused job back on the queue (the worker moves it paused → running); body `{reason_code}`; the named expert gets a patient-free email | Support staff, as above; flag `support_job_resume`; audited `support.job_resumed` on the case; 409 `job_not_paused`, `case_on_hold` |
| POST | `/support/jobs/{job_id}/requeue` | Put a failed job back on the queue (failed → queued, attempts reset; history kept in `job_support_actions`); body `{reason_code}`; the named expert gets a patient-free email | Support staff, as above; flag `support_job_requeue`; audited `support.job_requeued` on the case; 409 `job_not_failed` |

**Case setup (slice C)**

| Method | Path | Does | Notes |
|---|---|---|---|
| GET / POST | `/cases/{case_id}/members` | People on the case and their case role | Named expert or org admin |
| DELETE | `/cases/{case_id}/members/{member_id}` | Remove (history kept) | |
| GET / POST | `/cases/{case_id}/parties` | Parties to the claim, role keys from the pack | |
| PATCH / DELETE | `/cases/{case_id}/parties/{party_id}` | Edit or remove before serving | |
| GET / POST | `/cases/{case_id}/instructing-parties` | Instructing parties (two for a joint expert) | |
| PATCH | `/cases/{case_id}/instructing-parties/{ip_id}` | Change of firm (effective date) | |
| DELETE | `/cases/{case_id}/instructing-parties/{ip_id}` | End the instruction (history kept) | 409 if already ended |
| GET / POST | `/cases/{case_id}/instructions` | Instruction versions: letters and oral instructions | New version after lock reopens the question set |
| GET / POST | `/cases/{case_id}/links` | Linked cases | |
| DELETE | `/cases/{case_id}/links/{link_id}` | Remove a link | |
| POST | `/cases/{case_id}/conflicts/declare` | Declare a conflict mid-case; drafts the note | |
| POST | `/cases/{case_id}/withdraw` | Withdraw or record discharge `{reason}` | 🔒 |
| POST | `/cases/{case_id}/hold`, `/cases/{case_id}/resume` | Put on hold / resume | |
| PATCH | `/cases/{case_id}/jurisdiction` | Change jurisdiction before serving; packs re-stamped | 🔒; 409 after serving |
| POST | `/cases/duplicate-check` | Keyed-hash check of subject identifier + instructing party | Never stores the identifier |

**Records (slices A and B)**

| Method | Path | Does | Notes |
|---|---|---|---|
| POST | `/cases/{case_id}/pages/{page_id}/quarantine` | "Not this person's record" `{reason}` | A; audited; drafts the note |
| DELETE | `/cases/{case_id}/pages/{page_id}/quarantine` | Undo, until the image is deleted | A |
| POST | `/cases/{case_id}/pages/{page_id}/replace` | Upload a clearer copy (new number; old one superseded) | A |
| POST | `/cases/{case_id}/pages/{page_id}/split` | Cut a two-page scan in two: the halves get new numbers after the last page, the original stays (ADR 0019) | A |
| POST | `/cases/{case_id}/pages/{page_id}/rotate` | `{degrees: 90\|180\|270}` clockwise; re-read through `process_pages`; number kept | B; 202 + job |
| POST | `/cases/{case_id}/facts/{fact_id}/move` | `{to_page_no, word_ids}` move a checked fact to the clearer copy | B; expert only |
| GET / POST | `/cases/{case_id}/exhibits` | Audio, video, imaging: listed, never paged | A |
| GET | `/cases/{case_id}/bundle/versions` | What each delivery of records added | A |
| POST | `/cases/{case_id}/process/cancel` | Stop processing at a page boundary | A |
| POST | `/cases/{case_id}/process/retry` | Try again: put the case's failed processing jobs back on the queue | A |
| POST | `/cases/{case_id}/reprocess` | Opt in to a newer model; checked facts never change | A |
| GET / POST | `/cases/{case_id}/comments` | Comments on a page, fact or paragraph | D; never in reports |
| PATCH | `/cases/{case_id}/comments/{comment_id}` | Edit or resolve | D |

**Writing and reports (slices E and F)**

| Method | Path | Does | Notes |
|---|---|---|---|
| GET | `/cases/{case_id}/opinions/{opinion_id}/versions` | Saved versions | E |
| POST | `/cases/{case_id}/opinions/{opinion_id}/versions/{version_no}/restore` | Restore as a new version | E |
| GET | `/cases/{case_id}/report/versions/{v}/snapshots` | What was frozen at signing | F |
| GET / POST | `/cases/{case_id}/report/versions/{v}/servings` | Record each recipient, date and method | F, 🔒 |
| POST | `/cases/{case_id}/report/versions/{v}/withdraw` | Withdraw a served report `{reason}` (stays locked) | F, 🔒 |
| PATCH | `/cases/{case_id}/invoices/{invoice_id}/payment` | Unpaid, part paid, paid, written off | F |
| POST | `/cases/{case_id}/invoices/{invoice_id}/credit-notes` | Correct a sent invoice | F, 🔒 |

**Court (slices G and I)**

| Method | Path | Does | Notes |
|---|---|---|---|
| GET / POST | `/cases/{case_id}/court-directions` | Record an order; creates or moves deadlines | G |
| GET | `/cases/{case_id}/deadlines/{deadline_id}/changes` | Deadline history | G |
| GET / POST | `/cases/{case_id}/hearings` | Hearings | G |
| PATCH | `/cases/{case_id}/hearings/{hearing_id}` | Adjourn (new date), vacate, mark heard | G; marks packs stale |
| GET / POST | `/cases/{case_id}/written-question-rounds` | Batches of written questions with deadlines | G |
| GET / POST | `/cases/{case_id}/expert-meetings/{meeting_id}/participants` | Experts in the meeting | I |
| GET / POST | `/cases/{case_id}/expert-meetings/{meeting_id}/agenda-versions` | New agenda version; differences shown | I |
| POST | `/cases/{case_id}/expert-meetings/{meeting_id}/signed-external` | Upload a document signed outside Avodeck | I |
| POST | `/cases/{case_id}/court-bundles/{bundle_id}/supersede` | Re-issued bundle replaces the old one; new concordance | I |

**Close (slice H)**

| Method | Path | Does | Notes |
|---|---|---|---|
| POST | `/cases/{case_id}/legal-holds` | Stop deletion `{reason, until}` | Named expert or org owner, 🔒 |
| POST | `/cases/{case_id}/legal-holds/{hold_id}/release` | Lift the hold; retention resumes | 🔒 |
| GET | `/cases/{case_id}/audit` | The case's audit trail for the expert, including any support access | |

---

## 6. AI

### 6.1 Model roster

| ID | Model | Runs where | Used for | Mode |
|---|---|---|---|---|
| **M1** | Azure AI Document Intelligence `prebuilt-layout` | Azure UK South (API) | OCR of records, letters of instruction, witness statements, written questions, agendas: words, word polygons, confidence, handwriting flag, tables | Batch (worker) |
| **M2** | Azure AI Document Intelligence `prebuilt-read` | Azure UK South (API) | Cheaper text-only OCR for court bundles and the other expert's report | Batch |
| **M3** | Claude Sonnet 5, Bedrock **in-region** model ID | AWS London (API) | Workhorse: per-page extraction, question parsing, classification, linking, linting, comparison | Batch for pipeline; real-time for linting and screens |
| **M4** | Claude Opus 5.5, Bedrock **in-region** model ID | AWS London (API) | Hard two-document judgements only: opposing-report verification, conflicting accounts, joint-statement deviation | Real-time, low volume |
| **M5** | Claude Sonnet 5 **vision** (same endpoint as M3) | AWS London (API) | Second reading of low-confidence handwriting pages, identifier areas masked; shown only after the expert has transcribed | Batch |
| **M6** | Azure Speech real-time, language from the jurisdiction pack (en-GB at launch) + Custom Speech phrase list from the overlay pack (local drug names, abbreviations) | Azure UK South (API) | All dictation | Real-time streaming |
| **M7** | `bge-small-en-v1.5` embeddings (33M params, CPU) + pgvector | FastAPI worker, Railway Amsterdam | Finding candidate links: events to questions, facts to drafts, notes to served documents; ranking record entries for the focused review (ADR 0048) | Batch + real-time |
| **M8** | `bge-reranker-base` cross-encoder (CPU) | FastAPI worker, Railway Amsterdam | Re-ordering M7 candidates before M3 sees them | Real-time |
| **M9** | Microsoft Presidio + spaCy model for the pack's language + recognisers from the jurisdiction pack (at launch: NHS number mod-11, UK postcode, numbered street addresses) + DOB and per-case name list | FastAPI worker, Railway Amsterdam | Stripping identifiers before every M3/M4/M5 call | Inline |

Later, once confirmed as London in-region: Claude Haiku 5.5 can replace M3 for simple classification (T-13a, T-15a regex fallbacks) to cut cost.

**Not models (deterministic code):** perceptual hashing (`imagehash`), MinHash/LSH (`datasketch`), fuzzy matching (`rapidfuzz`), sequence alignment for trial pages, date normalisation (`dateparser`, date order from the jurisdiction pack), quote verification, all final checks except tone and expertise.

### 6.2 Rules every model call follows

1. **Identifiers out:** M9 runs first; names, the jurisdiction's identifier numbers, addresses and DOBs are replaced with tokens. Dates of events are kept.
2. **Structured output only:** Claude is called with a JSON schema (tool use), temperature 0 where the model takes one. Free text is never accepted where a schema exists. Each model family gets the thinking, temperature and tool-choice fields it accepts (`core/ai/request_shape.py`); a model of no known family is refused before anything is sent. A token-aware limiter (`core/ai/limiter.py`: tokens and requests a minute, calls in flight, output counted at a configured weight, one process only) exists and is not yet wired into any task.
3. **Provenance enforced in code:** every extracted item must list OCR `word_ids`. The server rejects any value that does not appear in those words (after normalising case, spacing and number format). One retry, then the item is marked "needs human".
4. **Claude labels, never invents:** where facts already exist (screens 14, 15, 22), Claude receives verified fact IDs and may only sort or link them.
5. **No opinion generation:** no prompt asks for an opinion, a conclusion or rewritten prose.
6. **Caching and batch:** a stable system prompt + schema sits at the head of each call (cached); pipeline calls go through batch where offered in-region.
7. **Logged for the methodology appendix:** model ID, region, prompt version and date for every task, never the content.
8. **Logging off:** Bedrock invocation logging off; Azure data logging off; no prompts or outputs in app logs.
9. **Prompts and schemas come from packs:** prompt templates are neutral and contain no country, specialty or case-type words. `pack.prompt_context()` injects, as data, the fact kinds and their field schemas, source types, record-system cues, vocabulary and date order. Output JSON schemas (e.g. allowed `kind` values) are generated from the merged pack registries, so a new specialty needs no prompt rewrite. Each prompt version is evaluated per pack combination in `evals/`.
10. **Document text is data, framed by the kit (`app/core/ai/prompt.py`):** every system prompt ends with the same one-sentence data rule, so no task template has to repeat it. The live clients send the pack context as labelled reference data and the document text as a labelled block between two marker lines; a line in the text that imitates the context header or a marker is prefixed `> `, so nothing in a document can be the real header or the real end marker. The context and schema never carry document text, and the direct path's prompt caching (system and tool) is unchanged.
11. **A hostile answer ends as an error, never as data:** an answer nested deeper than 64 levels is `InvalidOutput` (with an `ai_calls` row, never a raw `ValueError`); a rejected or mended answer is logged by schema place with list positions and model-chosen keys starred; a refusal reaches the caller with a code-shaped message only (letters, digits, `_`, `.`, `-`, at most 64, else `unknown`); the provider's own exception is not kept on the raised failure. `provenance.check` also refuses a value with a hidden, bidirectional, zero-width or control character; a number written `12,5` or `3/4` is one number (neither part alone is found in it); a hyphen with a space on both sides is a range, not a minus sign.
12. **Cell configuration is checked as a whole:** a model ID must match the in-region pattern in full (`fullmatch`); the Bedrock endpoint must be on the allow-list with no credentials in the URL, the default port, no padding or control characters, and the region of `AWS_REGION`; the direct API is refused in a production cell (ADR 0036). A call with no case may pass `person_token_limit` to `AiKit.run` for a per-person allowance over the last day.

### 6.3 AI tasks in journey order

| Screen | Task ID | Model | Trigger | Input | Output (schema fields) | Check before it's used |
|---|---|---|---|---|---|---|
| 01 Sign in | — | No AI | — | — | — | — |
| 02 Profile | T-02 Template mapping (optional) | M3 | Template uploaded | List of headings and styles from the .docx | `{heading, maps_to_section: intro|instructions|documents|chronology|opinion|range|summary|declarations|other}` | Expert confirms the mapping |
| 03 Today | — | No AI | — | — | — | — |
| 04 New case | T-DICT Dictation | M6 | Mic pressed | Audio stream | Transcript text + word timings | Expert edits; drugs and numbers highlighted; audio deleted |
| 04 New case | T-04 Prefill from letter (optional) | M1 → M3 | Letter uploaded | LOI OCR text | `{instructing_party_name, instructing_party_firm, instructing_party_type, party_role, other_side_name, due_date, court_track?, word_ids per field}` (allowed values from the packs; the person the case is about is never asked for, and the letter is read only once their name is recorded) | Expert confirms each field |
| 05 Conflicts | — | No AI | — | — | — | — |
| 06 Questions | T-06 Question and assumption extraction | M1 → M3 | LOI OCR done | LOI OCR text with word IDs | `questions[{number, text_verbatim, word_ids, para_ref, type: (from the case-type pack's question types), outside_expertise: bool, reason}]`, `assumptions[{text_verbatim, word_ids}]` | Exact-substring check; expert confirms each |
| 06 Questions | T-06b Issues in play (decision 0039, flag `focus_filter`) | M1 → M3 | In the `extract_questions` job | LOI OCR text with word IDs | `issues[{text_verbatim, word_ids, para_ref}]` | Exact-substring check by `letter.verify()`; expert confirms, edits or removes each issue |
| 06 Questions | T-06c Related words (decision 0039, flag `focus_ai_terms`) | M3 | Expert asks for words for an issue the pack's `focus_topics.yaml` does not cover | The issue wording only, identifiers stripped | `terms[]` (short search words only; no prose, no reason) | Expert ticks each word; a word is a search word, never a fact |
| 07 Preparing | T-07a OCR | M1 | Each page | Page image | Words, polygons, confidence, handwriting flag, tables | Low confidence → screen 10 |
| 07 Preparing | T-07b Per-page extraction | M3 (batch) | After OCR + M9 | Up to `extraction_batch_size` pages' words with IDs (page-keyed) + previous page header | `source_type`, `printed_dates[]`, `facts[{kind: (generated from the pack's fact-kind registry; at launch consultation, phone_consultation, home_visit, result, prescription, referral, letter, examination, safety_netting, missed_appointment, task), clinician_role, fields (schema per kind from the pack), value, word_ids}]`, `references_out[{described_document, date, word_ids}]`, `availability_evidence[{kind: received|filed|seen|sent_to_clinician, date, word_ids}]`, `actions_requested_of_clinician[{text, word_ids}]` | Value-in-span check; dates normalised by code; nothing shown until the page is read |
| 07 Preparing | T-07c Missing documents | M7 + M3 | All pages extracted | `references_out` list + document inventory | `{reference_id, matched_page | null, confidence}` | Unmatched → missing list; expert confirms |
| 07 Preparing | T-07s The recall sweep's question (decision 0049, flag `PIPELINE_LANES`) | The page's lane (1 or 2); never the picture lane | A lane left regions open that the sweep raises | The page's identifier-stripped words by ID, then each region's ID, word IDs and fixed labels | `regions[]`: `{candidate_id, has_fact, kind (pack kinds or null), entry_anchor, record_anchor, fields[{name, word_ids}]}`; closed lists and ids only, no value or text field | Only regions asked about and words of the page that touch them; values are built by code from the cited words |
| 09 Reader | T-07d Which entries may bear on the issues (decision 0048, flag `focus_ai_read`) | M3 | The sort finished and the version froze the `ai_read` search | The confirmed issues' text, at most ten a request, and entries no other search raised, outside the must-read core, as `<word id> <word>` lines, identifiers stripped | `results[]`: `{entry, issue_results[] {issue, grade (none, may, clear, cannot_assess), reason (closed pack list), spans[] (1 or 2, from and to word ids)}}`; reason and spans only for may and clear; closed lists and ids only, no text field | Raises only: `clear` and `may` add a raise. A grade the pack says needs a read owes the page one; so does `cannot_assess` and an entry that failed. Checked entry by entry; an entry with no valid answer is not covered, never "no link". The expert reads the record |
| 07 Preparing | Duplicates, gaps, ordering | No AI | — | — | — | Expert reviews duplicates |
| 08 / 08b | — | No AI | — | — | Template email | Expert edits before sending |
| 09 Reader | — | No live AI | — | Shows T-07b results after the page is marked read | — | Correct / Not right / Change a detail |
| 10 Couldn't read | T-10 Second reading | M5 | After expert transcribes, or expert asks | Masked page image | `{lines[{text, confidence}]}` shown as a comparison | Expert's text is authoritative; then T-07b reruns on it |
| 10 Couldn't read | T-DICT | M6 | Mic | Audio | Transcript | Expert edits |
| 11 Timeline | T-11 Link events to questions | M7 → M8 → M3 | After extraction; on new verified facts | Questions + candidate facts | `{fact_id, question_id, relevant: bool, reason}` | Shown as suggested links; expert confirms |
| 12 As the clinician saw it | — | No new AI | Uses `availability_evidence` from T-07b | — | Code decides: visible only if available on or before the consultation date | Unknown shown as unknown; expert can override with reason |
| 12 As the clinician saw it | Guidance in force | No AI | — | Curated guideline table (sources from the overlay pack) | — | Expert confirms |
| 13 Things to look at | T-13a Does this text count as action / safety-netting? | M3 | Rule finds a candidate | The specific spans + the rule | `{label: action_taken|no_action|safety_netting|none, word_ids}` | Expert marks Relevant / Not relevant / Explained elsewhere |
| 13 Things to look at | T-13b Custom check builder (later) | M3 | Expert describes a check | Plain-English description | Rule JSON (event types, time window, condition) | Previewed on this case before enabling |
| 14 Points against | T-14a Sort facts for and against | M3 | Question opened | Question + verified fact IDs with text | `{fact_id, side: supports_claim|supports_clinician|neutral, reason}` | Can only use supplied IDs; expert moves and accepts |
| 14 Points against | T-14b Relevant facts not yet used | M7 → M8 → M3 | Draft saved | Draft text + unused verified facts | `{fact_id, why_relevant}` | Expert dismisses or uses |
| 14 Points against | T-14c Conflicting accounts | M1 → M4 | Witness statement uploaded | Statement text + retrieved verified facts | `claims[{text_verbatim, word_ids}]`, `verdicts[{claim_index, fact_ids, verdict: supports|contradicts|not_addressed}]` | Both quotes shown side by side; expert confirms |
| 15 Opinion | T-DICT | M6 | Mic | Audio | Transcript | Expert edits |
| 15 Opinion | T-15a Lint | Regex first, then M3 | Pause or save | Paragraph + its citation objects + expert's specialty | `issues[{sentence_index, type: uncited_fact|loaded_language|outside_expertise, words}]` | Warnings only; never rewrites; dismiss with reason |
| 16 Report | — | No AI | — | — | — | — |
| 17 Final check | T-17 Tone and expertise pass | M3 (T-15a over the whole report) | Final check run | Whole report | Same schema as T-15a | All other 26 checks are code |
| 18 / 18b / 19 | — | No AI | — | — | — | — |
| 20 Written questions | T-20a Extract questions | M1 → M3 | Upload | Questions document | Same schema as T-06 | Exact-substring check; expert confirms |
| 20 Written questions | T-20b Classify and link | M7 → M3 | After extraction | Question + served-report paragraphs | `{question_id, classification: (from the jurisdiction pack, e.g. clarifies|goes_beyond), paragraph_ids[], reason}` | Expert decides (legal judgement) |
| 20 Written questions | T-DICT | M6 | Mic | Audio | Transcript | Expert edits |
| 21 New material | New pages | T-07a/b/c | Upload | New pages | As screen 07 | Blind read applies |
| 21 New material | T-21a May matter | M7 → M3 | New pages extracted | New facts + questions | `{fact_id, question_id, why}` | Expert reads the page before the suggestion shows (rule 3) |
| 21 New material | T-21b Other expert's claims | M2 → M3 | Report uploaded | Report text | `claims[{text_verbatim, word_ids, cited_page, cited_value}]` | Expert reviews |
| 21 New material | T-21c Verify claims | Code, then M4 | After T-21b | Claim + text of cited page (+ nearby pages from M7) | `{status: matches|wrong_page|wrong_value|not_on_page|contradicted, evidence_word_ids}` | Code checks page and value first; M4 only for the rest; both quotes shown |
| 21 New material | T-21d Compare positions | M3 | After T-21b | Expert's paragraphs + other expert's paragraphs per question | `{question_id, own_paragraph_ids, their_paragraph_ids}` | Verbatim side by side, no summary |
| 21b Corrections | T-21e Dependent paragraphs | Code, then M3 | Paragraph changed | Changed paragraph + paragraphs sharing citations | `{paragraph_id, depends: bool, reason}` | Expert reviews each |
| 21b Corrections | T-DICT | M6 | Mic | Audio | Reason for change | Expert's words only |
| 22 Expert meeting | T-22a Agenda items | M1 → M3 | Agenda uploaded | Agenda text | Same schema as T-06 | Expert confirms |
| 22 Expert meeting | T-22b Prefill from served report | M7 → M3 | After T-22a | Agenda item + served paragraphs | `{agenda_id, paragraph_ids[]}` (verbatim text inserted by code) | Expert edits |
| 22 Expert meeting | T-22c Deviation check | M4 | Position saved | Draft position + linked served paragraphs | `{status: consistent|changed|unclear, reason}` | "Changed position" warning; expert records the change |
| 23 Court bundle page numbers | T-23 OCR | M2 | Court bundle uploaded | Page images | Words only | — |
| 23 Court bundle page numbers | Matching | No AI | — | — | Concordance | Low scores reviewed by expert |
| 24 Trial pack | T-24 Nothing new on the day | M7 → M3 | Pack built | Each note sentence + candidate served passages | `{sentence_index, source: {document, paragraph_id} | null}` | Unsourced notes flagged; expert decides |
| 25 Witness box | — | No AI (offline; cannot call APIs) | — | — | — | — |
| 26 Close | — | No AI | — | — | — | — |

### 6.4 Volume per case

| Model | Calls per case | Main tasks |
|---|---|---|
| M1 Layout OCR | ~1,270 pages + LOI and other documents | T-07a, T-06, T-14c, T-20a, T-22a |
| M2 Read OCR | ~4,000 pages (court bundle) + other expert's report | T-21b, T-23 |
| M3 Sonnet 5 | ~80–90 (batches of up to 10 pages; a cut-off batch is split in half and asked again) + ~100–300 smaller calls | T-07b and everything else |
| M4 Opus 5.5 | ~10–60 | T-14c, T-21c, T-22c |
| M5 Vision | ~30–130 pages (low-confidence handwriting only) | T-10 |
| M6 Speech | 3–5 hours of audio | T-DICT |
| M7 / M8 | Thousands, on your own CPU at no API cost | Candidate search |
| M9 Presidio | Before every M3/M4/M5 call, on your own CPU | Identifier stripping |

### 6.5 What to measure

- **T-07b extraction:** precision = verified ÷ (verified + not right); recall, measured with a hand-labelled synthetic set; rate of value-in-span rejections.
- **T-07a / T-10 handwriting:** share of pages sent to screen 10; share where the expert's text differs from M5's.
- **T-06 / T-20a / T-22a:** questions confirmed unchanged ÷ total.
- **T-11 / T-14 / T-21a:** suggested links accepted ÷ suggested.
- **T-15a lint:** warnings dismissed ÷ raised (too many dismissals = too noisy).
- **T-21c / T-22c:** discrepancies the expert confirmed ÷ flagged.
- **T-DICT:** edits per 100 words; drug and number corrections counted separately.

---

---

## 7. Bundle pipeline (worker)

**Batch pipeline per case:**
1. **Ingest:** S3 upload → ClamAV → pikepdf/qpdf split and repair → pypdfium2 render (150–200 dpi) → hashes (FastAPI worker on Railway). Never PyMuPDF (AGPL).
2. **Text layer or OCR:** for each page, check for a usable embedded text layer (born-digital hospital letters, discharge summaries, results). If present, read words and their boxes directly with pypdfium2, give them `word_ids` in `ocr_words` like any OCR output, and skip Azure; set `pages.text_source = 'embedded'`. Treat the layer as unusable (send to OCR) if it is empty, mostly non-dictionary characters, or covers only part of a page that also contains an image of text (scans with a stamped header). Everything else goes to Azure DI Layout (UK South), bounded concurrency, `text_source = 'ocr'`. Embedded-text pages get confidence 1.0 and are never sent to screen 10 for unreadable text. Docling and other local layout models are not used (see decision 0009).
3. **Triage:** confidence + OCR/VLM disagreement → screen 10; Claude vision fallback with identifier boxes masked.
4. **PII stripping:** Presidio + case dictionary (dates kept).
5. **Classification + event extraction:** Sonnet 5 calls batching up to `AiSettings.extraction_batch_size` pages per call (default 10, never more than 10; page-keyed request/response, each page's word IDs scoped to that page) with cached system prompt + JSON schema, returning source type, clinical and availability dates, and facts with OCR word IDs.
6. **Deterministic verification:** value-in-span, date normalisation in the pack's date order, schema validation; one retry, then "needs human". A page that passes all of that but still ends up with too little extracted (no kept facts, or kept facts/entries covering under half its countable words) is also flagged "needs human" (`no_facts` / `low_coverage`), unless it already has a reason from OCR or the words check. A page with enough words whose entries cover under 80% of them is asked once more (`low_entry_coverage`), and is never flagged for that alone.
7. **Case-level passes:** dedup, missing references, gaps, anomaly rules, availability computation.
8. **Indexing:** Supabase Postgres full-text + pgvector; timeline view. If focused review is on and the issues are confirmed, `score_focus` is queued: it runs each search the version froze (words, codes, meaning per entry, rules) and each can only raise an entry (ADR 0048).
9. **Notify:** Resend email (no patient data) + in-app update via server-sent events from FastAPI.

**Page-batch jobs (flag `PIPELINE_BATCH_PAGES`, default 0 = off; ADR 0038).** The worker offers small hooks for a parent job that reads pages in child jobs: a handler raises `JobParked` to leave its job `running` with no queue row; a queue row for a `done` job is ended unrun; `registry.sweep(name)` runs a handler in every housekeeping round; `ctx.limit_checkouts(cap)` bounds the pool connections one job holds (`checkout_cap(pool_max, concurrency)`); `ctx.progress(..., monotone=True, job_id=...)` never lowers `pct`. Settings: `PIPELINE_BATCH_PAGES`, `PIPELINE_BATCH_WINDOW` (default 2, at most `WORKER_CONCURRENCY - 1`; the worker warns at start otherwise) and `PIPELINE_BATCH_MIN_PAGES`. A pause `busy_processing` is not resumable (the job keeps no queue row). Migration 9003 re-queues a batch child with no case lock; 9004 puts `pipeline_batches` and `pipeline_runs` first in the purge order.

**Real-time vs batch:** real-time for dictation, linting, fact chips, filters, report assembly and final checks; batch for OCR, extraction, duplicates, checks, court-bundle matching and opposing-report verification. Use Bedrock batch where the in-region model supports it, otherwise on-demand with prompt caching (stable system prompt + schema at the head of each call).

---

## 8. How we build

### 8.1 Principles

- Vertical slices, each owning its screens, endpoints, tables, AI tasks and tests end to end.
- A short shared foundation first; slices then run in parallel.
- Contract first: schemas, stub endpoints, migration and regenerated client before code.
- Test-first (red → green → refactor); tests are frozen during implementation (hook-enforced, CI-checked).
- Small, always-deployable merges behind feature flags.
- Synthetic bundles only until the compliance basics are done (DPIA, ICO registration, provider DPAs, expert processor agreement, Cyber Essentials).
- Every slice is shown to 2–3 design-partner experts as it lands.

### 8.2 Test layers

| Layer | Tool | Written first from | Example |
|---|---|---|---|
| Acceptance (per screen) | Playwright | Screen spec + canvas | Opening a page shows no suggestions until it's marked read |
| API contract | pytest + httpx; Schemathesis | Section 5 endpoints | `GET /pages/118/facts` returns 423 before `/read` |
| Database and security | pytest against local Supabase; pgTAP for RLS | Data model | Expert B gets 404 on expert A's case |
| Service and domain | pytest | Root rules | A fact whose value isn't in its cited words is rejected |
| AI tasks | pytest with recorded responses; separate nightly live evaluation | Section 6 tasks | T-06 questions exactly match the letter's text |
| Frontend components | Vitest + Testing Library | Design system + glossary | "Please check" badge uses the dashed border and plain wording |
| Accessibility | axe in Playwright | Design brief | WCAG AA; buttons at least 52px |

**Non-negotiable tests, written in the foundation week:**
- Blind read: facts return 423 until the page is read.
- Ownership: another expert's case returns 404 on every case route.
- Provenance: a value not in its cited words is rejected; only verified facts can be cited.
- Locked report: editing a served version returns 409; changes go through the supplementary report flow.
- Step-up: 🔒 endpoints refuse a session without recent MFA.
- Server-side only: the frontend build contains no Supabase, Azure or AWS hosts; the CSP allows only the API.
- Home region only: Claude calls use only the cell's in-region model IDs (UK: London).
- No patient text in logs: a made-up identifier (from each pack's recogniser) and name never appear in log output.
- Pack-driven: core flows give different words and rules under the fixture packs (3.6).
- No generated opinion: AI outputs contain no free-prose fields.

**AI testing:**
- **Normal tests:** Bedrock, Azure OCR and Azure Speech are replaced with recorded responses from the synthetic bundle, so tests are fast, free and identical on every run.
- **Nightly evaluation:** the real models run against a hand-labelled synthetic bundle. It fails if extraction precision falls below threshold or the share of pages sent for manual reading rises.
- **Focused review searches:** `make eval-focus` runs each search over bundles of planted hard cases, offline and free, and prints which planted rows it raised and missed as counts and row ids. It shows how planted cases are handled and says nothing about real records. A search merges when it raises every planted row assigned to it and switching it off lowers no other raise.

### 8.3 Foundation

- **Platform:**
  - Login through FastAPI with the cookie session, MFA (with recovery codes), CSRF and step-up; device sessions.
  - The `people`, `experts`, `organisations` (personal ones only at launch), `memberships`, `cases`, `case_members`, `documents`, `pages`, `jobs`, `notifications`, `notification_preferences`, `feature_flags`, `audit_log` and `idempotency_keys` tables, with RLS.
  - `require_case_access(action)` and the permissions matrix (`docs/spec/permissions.md`) as one tested table.
  - ETag/If-Match and `Idempotency-Key` middleware; scheduled jobs keyed by date; per-case job lock.
- **Files:** chunked uploads, file streaming, and the job queue with server-sent progress events.
- **AI kit:**
  - Presidio identifier stripping.
  - Bedrock client pinned to London in-region models.
  - Azure OCR client.
  - Provenance validator.
  - `ai_calls` logging.
  - Recorded-response fixtures.
- **Dictation kit:** WebSocket relay to Azure Speech, plus the reusable dictation box.
- **Frontend shell:**
  - Design-system components from the canvas.
  - Case header with step pills, and the glossary.
  - Typed API client from OpenAPI.
- **Core contracts, defined now and filled by other slices:**
  - the `facts` table and its statuses;
  - the `questions` table;
  - the `report_versions` table;
  - the "needs you" interface each slice registers with Today (03).
- **Country-neutral seams (section 3):** `jurisdiction` on cases, the `JurisdictionPack` interface and the `gb-eaw` pack, i18n keys for every string, region config (`REGION=uk`) with the cell allow-list.
- **Operations:** CI, staging and production deploys, and the non-negotiable tests.
- **Engine seams (section 3):** `case_type`, `specialty` and `expert_role` on cases; the pack loader with all four layers (only `gb-eaw`, `clin-neg-breach` and `general-practice` filled in); registries for fact kinds, source types, question types, lanes, checks and report sections; workflow steps from the case-type pack; organisations and memberships (personal organisations at launch; teams in slice O); "clinician", "subject" and "instructing party" in code.

### 8.4 Slices

| Slice | Screens | Owns (backend) | AI tasks | Needs | Gives to others | Phase |
|---|---|---|---|---|---|---|
| **A. Bundle pipeline** | 07, 08, 08b | Worker pipeline (split, OCR, extraction, dates, duplicates, gaps, missing items); `ocr_words`, `facts` (writes), `missing_items`, `record_gaps`, `instructing_party_requests`; append-records route | T-07a/b/c | Foundation | Facts with word references, page images; reused by G for new pages | MVP |
| **B. Reader** | 09, 10 | Page endpoints with blind-read gating (423), `page_reads` log, `fact_verifications`, transcription and re-extraction | T-10 | Facts (stub data until A lands) | **Verified facts**, cited by every later slice | MVP |
| **C. Case setup** | 02, 04, 05, 06 (+ Today cards) | Profile, roles, template parsing, signature; case creation and uploads; conflicts; question and assumption extraction | T-02, T-04, T-06 | Foundation | Confirmed questions, expert profile and template | MVP |
| **D. Understand** | 11, 12, 13 | Timeline, fact–question links, availability computation, curated guideline table, checks engine (rule types in code, rule instances in packs) and findings | T-11, T-13a | Verified facts (B), questions (C) | Links and findings for E and F | MVP (12 basic) |
| **E. Write** | 14, 15 | Points for and against, range notes, witness-statement comparison, opinion workspace, citation objects, linting | T-14a/b/c, T-15a | Verified facts, questions, links | Opinion text and citations for F | MVP |
| **F. Report and sign** | 16, 17, 18, 18b | Word assembly in the expert's template, compliance checklist from the pack, methodology appendix, 28 final checks, signing, locking and hashing, serving, time tracking, invoices | T-17 | Opinions (E), template (C), page-read log (B) | **Locked served versions** for G, I and H | MVP |
| **G. After serving** | 19, 20, 21, 21b | Deadlines (pack calendars and timezones), written questions, new records (reusing A), other expert's report verification, corrections and supplementary report | T-20a/b, T-21a–e | Served version (F), pipeline (A) | Updated positions for I | Phase 2 |
| **H. Close and compliance** | 26 | Export ZIP, retention, scheduled deletion with crypto-shredding, deletion certificate, archive and reopen | None | Foundation | Proof of deletion; DPIA evidence | MVP |
| **O. Organisations and accounts** | Organisation settings, members and invites, account and security, notification preferences | Team organisations, invites, role changes, leaving, reassignment, organisation and account closure, custodian, billing profiles, support access grants | None | Foundation | Teams for agencies, chambers and NHS teams; the same cases now shared by role | Phase 2 |
| **I. Trial** | 22, 23, 24, 25 | Expert meetings and e-signature webhook, court-bundle OCR and page matching, trial pack PDF, offline package | T-22a/b/c, T-23, T-24 | Served version (F), positions (G) | — | Phase 3 |

**Today (03)** belongs to the foundation. Each slice registers its own "needs you" items, e.g. A adds "bundle ready", B adds "pages left to read", G adds "written questions due" (labels from the pack).

**Later slice (not in the MVP):** **J. Examination and prognosis**: subject's account and examination findings (structured, dictated), injury list with the expert's prognosis, before/after-accident view on the timeline, condition-and-prognosis report sections. Needed for `clin-neg-causation`, `pi-condition-prognosis` and similar packs.

### 8.5 Running slices in parallel

```
Order (not weeks):
You:      Foundation stage 1 → stage 2 → review/merge ─────────────────▶
Lane 1:                                  A Pipeline  →  B Reader  →  D Understand
Lane 2:                                  C Setup     →  E Write   →  F Report & sign
Lane 3:                                  H Close     →  (help F: final checks) → G, O (Phase 2)
```

**Realistic effort (part-time, one reviewer):** foundation 4–6 weeks (stage 1 about 3–4, stage 2 about 1–2); each MVP slice 2–4 weeks; MVP about 4–6 months. Re-estimate after the foundation, using how long its pieces actually took.

- **Three lanes at once,** the most one reviewer can handle. Each slice runs as its own Claude Code session in its own git worktree and branch.
- **Stubs keep lanes moving:** B can start on stub facts before A finishes, and E on stub verified facts, because the contracts were fixed in the foundation.
- **After the MVP:** G, then I.

**Rules that keep the split clean:**
- Each slice writes only its own tables. It reads others' data through their endpoints or the shared contracts.
- Migration number ranges: foundation 0000–0099, A 0100–0199, B 0200–0299, C 0300–0399, D 0400–0499, E 0500–0599, F 0600–0699, G 0700–0799, H 0800–0899, I 0900–0999, O 1000–1099.
- Changes to the foundation, design system or a contract are requested by the slice and approved by you.
- Contracts only grow: endpoints can gain fields, never break.

### 8.6 Order and phases

1. Line up 2–3 design-partner experts; usability test the canvas prototype with them.
2. Foundation stage 1 (local), test-first. Alongside it, set up the cloud accounts and run spikes 1–4 and 8 (`docs/spikes/`); update decisions if any fail.
3. Foundation stage 2 (cloud services, deploys).
4. Slices A + C + H in parallel, then B + D, then E + F. That completes the MVP.
5. Alongside the build: the compliance basics before any real data.
6. Pilot with one expert on one consented case.
7. Paid design partners.
8. Phase 2 (slices G and O), then Phase 3 (slice I), in the order real usage suggests.

At every gate (before the MVP, each phase, each new country or specialty) run the phase-gate re-audit in 10.14; `scripts/check_spec.py` must report no gaps.

**Also sort early:** professional indemnity and cyber insurance; terms stating the expert is responsible for their opinion; a short incident-response plan.

---

**Expansion order after launch** (each only when the previous one has paying users and a stable accuracy score):
1. Specialty packs for clinical negligence breach: emergency medicine, orthopaedics, obstetrics.
2. Causation and condition-and-prognosis in clinical negligence (needs slice J).
3. Personal injury condition and prognosis (non-whiplash).
4. Another country (Australia first), as a new cell plus a jurisdiction pack. The likely first Australian market is IME work for compensation schemes, piloted in Victoria (WorkSafe Victoria and TAC), which needs slice J and a base `ime` case-type pack. NSW is unsettled by its 2025 reforms until 2027. See `docs/research/background.md`.

---

## 9. Security and compliance requirements that change the code

- **Login:** password only (ADR 0025); every expert sets up MFA, asked for at the first risky action, and rule 10 step-up (`aal2` in the last 10 minutes) guards sign, send, export, delete and retention changes; a risky action from a session without a code answers 403 `mfa_required` (`mfa_enrolled` says whether to set it up) and after 10 minutes 403 `step_up_required`; session in an httpOnly, Secure, SameSite=Strict cookie; CSRF token on state changes; 30-minute inactivity timeout; sign-ins logged.
- **Cloud credentials:** App Platform can't assume AWS IAM roles, so each service (api, worker, deletion job) has its own narrowly scoped IAM user: Bedrock invoke on the named London model ARNs only, KMS on the cell key only, every request restricted to eu-west-2 by policy condition. Keys live in App Platform encrypted environment variables, are rotated every 90 days, and CloudTrail alerts on any use outside eu-west-2 or any new key creation. Moving to IAM Roles Anywhere (short-lived certificate-based credentials) is in `docs/decisions/deferred.md`.
- **Data:** encryption at rest (Supabase) plus per-case envelope keys for page text and images, wrapped by AWS KMS London (ADR 0010), so deletion can crypto-shred. Slices call `core/crypto.py` only.
- **Row-level security speed:** SELECT policies use the per-query allowed-id set (`app.accessible_case_ids(action)`, `app.accessible_bundle_ids(action)`, migration 0052), not a function call per row; a test proves the sets equal `can_access_case` and `can_access_bundle`. `ai_calls` still checks a row at a time (its policy also covers rows with no case), so the report's summary of a case's AI calls goes through `app.report_ai_call_summary` (0620), which checks access once.
- **Status changes:** only those in `docs/spec/state-machines.md`, enforced in services and by database triggers.
- **Threats and failures:** `docs/security/threat-model.md` and `docs/spec/failure-modes.md`; each row maps to a test.
- **Logs:** append-only, hash-chained audit, page-read and verification logs. A trigger refuses any update or delete of `audit_log` (only `postgres`, break-glass, is exempt), and the database, not the writer, stamps its time. A worker sweep (`app.core.chain_check`, migration 9009) re-verifies the audit chain and every case's page-read and verification chains in slices every housekeeping round and logs an error naming only `seq` numbers and counts when one breaks. The chains are unkeyed and have no external anchor: an owner of the database could rewrite the whole chain consistently. A periodic signed checkpoint (the audit head hash and the case chain heads, signed with a key held outside the database and written to a separate store, e.g. an object-locked S3 bucket) would close that; it is a policy item, not built. Rows also carry no before-and-after values and no request id (the request id is set per transaction as `app.request_id` but not copied into the row); adding both is a change to every writer.
- **Source columns:** a document's `sha256`, `bundle_id`, `kind` and `filename` never change, its `storage_path` can only be cleared, its page count is set once, and a page never changes document (migration 0074). The API role cannot write what a page was read from (`image_path`, `text_source`, `ocr_confidence`, `handwriting`; it can clear the first two to read a page again).
- **Processing version:** `ai_calls.job_id` joins a call to `jobs.code_version`; OCR calls record the model and the service's API version (`ai_calls.api_version`). Output tables that carry `job_id` (`points`, `relevant_facts`, `witness_claims`, `second_readings`, `instruction_extractions`, `check_runs`, `report_builds`, `pipeline_runs`, ...) recover the code version by joining `jobs`, and the model by `ai_calls` on the same job and `task_id`.
- **AI:** Bedrock invocation logging off; Azure data logging off; no prompts or outputs stored anywhere except `ai_calls` metadata.
- **Deletion:** retention per case (pack default), scheduled deletion across every registered case table and storage path, with a certificate stating the backup expiry date.
- **Sub-processors:** each provider listed with region; anything outside the cell carries no patient data (Resend, Stripe, Sentry, PostHog, Vercel).
- **External sharing:** colleague spot-checks share watermarked page crops only, via expiring links with email codes.

---

## 10. Behaviour rules

Section 4 says what is stored; this section says how it behaves: who can do what, what happens when there are several of something, when things change, and when people leave. Every rule here has a test in the owning slice. The permissions matrix is in `docs/spec/permissions.md`, end-to-end scenarios in `docs/spec/scenarios.md`, and one line per table in `docs/spec/behaviour-index.md`. Decisions with legal weight are recorded in ADR 0012 and marked **(legal check)** until a lawyer confirms them.

### 10.1 People, organisations and access

- **One identity per person per cell.** One email, one password, one MFA. The global directory maps an email to its cell(s); a person registered in two cells chooses the country at sign-in. Case data never crosses cells.
- **Organisations.** Every person has a personal organisation (created at sign-up, cannot be deleted while it holds cases). Teams (agencies, chambers, NHS teams) are further organisations. Each case belongs to exactly one organisation, chosen when the case is created ("Who is this case for?", default the personal organisation).
- **Roles in an organisation:** owner, admin, expert, assistant, viewer (`docs/spec/permissions.md`). Assistants and viewers see only the cases they are assigned to; admins and owners see all the organisation's cases. Only the named expert signs, verifies facts, writes opinions or serves.
- **Named expert.** `cases.named_expert_id` is the person whose evidence it is. Reading (`page_reads`), fact verification and opinions are personal: only the named expert's reads and verifications make facts citable in their report. Other people on a case (supervisor, assistant, co-expert) can view and comment, never verify or sign.
- **Case members.** `case_members` adds a specific person to a case with a case role (assistant, supervisor, co-expert, viewer), for example an agency assistant or a supervising consultant.
- **Access rule (replaces "belongs to the signed-in expert"):** a person may act on a case if they are its named expert, or a case member whose case role allows the action, or an owner/admin of its organisation for administrative actions only (not reading patient content unless also a case member). `require_case_access(action)` in `core/auth/` is the only check; RLS mirrors it.
- **Unified dashboard.** Today lists every case and deadline from all the person's organisations, with an organisation badge and a filter. Notifications follow per-organisation preferences.
- **What follows the person, not the organisation:** professional identity, registration, CV and training, signature, declaration, conflict checks (across all their cases in all organisations) and balance figures (across all their work).
- **What can sit on either:** report template, letterhead, default retention, billing details. Organisation policy can require its template and set retention limits; otherwise the person's defaults apply.
- **Invites.** By email, role chosen by an owner or admin (step-up), expire after 7 days, single use. Accepting creates a membership.
- **Leaving an organisation.** The membership ends (`ended_at`). Access to that organisation's cases ends, **except** that the named expert keeps access to every case on which they are named, including all court-stage actions, for as long as the case exists. The organisation keeps its administrative copy. Both receive deletion certificates. **(legal check)**
- **Reassignment.** Before a report is served, an owner or admin may change the named expert, with the outgoing expert told. The new expert starts their own reading and verification from zero (reads and verifications are personal): the database puts every checked fact back to a suggestion when the named expert changes (migration 0031), restoring an edited fact's suggestion, and only the named expert's reads count for citing. After serving, a case cannot be reassigned: a replacement expert gets a new linked case (`case_links.kind = replaces`), with the bundle copied only with the instructing party's consent recorded (`core/contracts/replacement.py` creates the case, the link and the consent record; copying the bundle is slice A's, not yet built).
- **Organisation closure.** Only an owner can close an organisation, after every case is exported, deleted or (unserved) transferred. Served cases stay until retention ends, and named experts keep access.
- **Account closure.** A person can close their account after exporting. Unserved personal cases are deleted (step-up). Served cases are locked and kept until retention, because the expert may still be called to court; the account becomes sign-in-only for those cases. **(legal check)**
- **Death or incapacity.** A person can name a records custodian in their profile. With evidence, support can transfer custody of served cases to that custodian or to the organisation, read-only, for the retention period (`custody_transfers`; the case role `custodian` takes only the read actions, permissions.md). **(legal check)**
- **Controller and processor.** For personal-organisation cases the expert is the data controller; for team cases the organisation is; Avodeck is the processor in both, under a data processing agreement accepted at sign-up and on organisation creation. **(legal check)**
- **Support access.** Avodeck staff cannot see case content. Support works from metadata. Break-glass access needs the named expert's time-limited consent (24 hours, one case), is logged in the audit trail and shown to the expert.
- **MFA recovery.** Ten one-time recovery codes at enrolment. Without codes: identity re-verification, a 24-hour delay and notice to the account email; organisation admins cannot bypass it.
- **Email change.** Confirm from both the old and new address; step-up required.
- **Audit.** Every audit row records the person, the organisation they acted for, the case, the action and the target.

### 10.2 Cases, parties and instructions

- **Parties.** `case_parties` holds any number of parties, each with a role key from the packs (e.g. instructing side, other side) and a name, for example a claim against both a GP and a hospital trust.
- **Instructing parties.** `case_instructing_parties` holds one or more (single joint experts are instructed by both sides). For a joint instruction, every communication drafted by Avodeck is addressed to all instructing parties, and serving records each recipient. Changes of firm are kept with effective dates; drafts go to the current firm.
- **Subject status.** Living, deceased or minor (with a litigation friend), keys from the packs. It changes vocabulary ("the deceased") and nothing else in code.
- **Instructions are versioned.** `instruction_versions`: the original letter, supplementary letters and dated oral instructions. Questions belong to an instruction version. A new question after the set is locked reopens the set (state machines); the report records which instruction versions it answers.
- **Conflicts mid-case.** The expert can declare a conflict at any time. Avodeck drafts the note to the instructing parties; the expert may continue (with disclosure) or withdraw.
- **Withdrawal and discharge.** Case status `withdrawn`, with reason (expert withdrew, discharged, permission refused, conflict). Served reports stay locked; retention starts.
- **Duplicate cases.** On creation Avodeck warns if one of the person's cases has the same subject identifier (compared as a keyed hash, never stored in clear) and instructing party.
- **Linked cases.** `case_links` (related claim, inquest, previous instruction, replaces). Links show on each case and never share data automatically.
- **Jurisdiction.** Set at creation. It can change only before serving; packs are re-stamped and the expert is warned what changed.
- **On hold.** A case can be put on hold (stay, awaiting records). Reminders pause; nothing is deleted.

### 10.3 Records

- **Wrong-patient pages.** The expert marks pages "not this person's record", or accepts a suggestion. The pipeline suggests when identifiers on a page (from the pack's recognisers) do not match the case subject. The page is then:
  - quarantined: hidden, excluded from AI, facts, search, citations and exports;
  - replaced in the reader by a placeholder that keeps its number ("Page removed: not this person's record, date, reason");
  - stripped of any facts, which are rejected with that reason (cited ones fail the final check);
  - scheduled for deletion of its image and text after the instructing party is told (drafted note).
  Every step is audited. MVP scope.
- **Which picture was read (0250).** A read names the version of the page's picture that was sent to that person. A read of a superseded version is kept as history and the screen fetches the new picture. The receipt proves delivery of a specific picture to a specific person; it does not prove understanding.
- **Clearer copies.** A replacement page gets the next number. The old page is marked superseded (`pages.superseded_by_page_id`) and stays readable. New suggestions are extracted from the new page. The expert can move a verified fact to the clearer copy in one click; this never happens automatically.
- **Rotation.** Rotating a page re-runs OCR and keeps its number. Verified facts on it stay; their boxes are re-mapped, or flagged "Please check" if the words moved.
- **Inputs other than PDF:**
  - images (JPEG, PNG, TIFF, HEIC) become PDF pages;
  - emails (.eml, .msg) are rendered as pages, with attachments as separate documents;
  - Word files are converted;
  - zip files are unpacked with a manifest.
  Audio, video and medical imaging files (DICOM) are stored as exhibits, listed in the bundle summary as "not readable by Avodeck", and never given page numbers.
- **Foreign-language pages** are detected and flagged; there is no machine translation. A draft request for a certified translation is offered.
- **Reprocessing.** A new OCR or AI model never reprocesses existing cases automatically. The expert may opt in per case; verified facts never change, and new suggestions are labelled with their model version.
- **No redaction of source records.** The bundle is evidence and is kept as received. The reader shows every page exactly as received, identifiers included (the expert needs them, e.g. to spot another patient's page). Identifiers are removed only from what leaves the expert's view: AI calls, logs, emails, and colleague spot-check crops.
- **Bundle versions.** Each batch of appended records forms a new bundle version (v1, v2…). The index and summary show what each version added.
- **Focused review (decision 0039; planned, flag `focus_filter`).** When the named expert confirms the issues in play, each record entry is put in one pile: match, possible, always shown, could not be read reliably, not matched. The pack's `focus_topics.yaml` widens each issue into related words; abbreviations are matched as whole words and one-letter slips are tolerated in longer words.
  - Nothing is hidden. Page order and search stay one tap away. The reading order shows two lists, "To read" and "Other pages", and says why an entry is there only once its page has been read (seventh review C.1).
  - The must-read core (decision 0048) is stored apart from the pile, with the first reason that applies: dated in the version's period, no date, or a kind or source the pack always shows. A word match or an unreadable page never takes an entry out of it.
  - The words search keeps every place it finds (`entry_focus_raises`), the pack's guarded short forms and word groups included, and labels a mention that reads as absent, past or about the family. A labelled mention raises like any other. No search removes a raise or lowers an entry, and sorting a version again only adds to it, whatever today's packs say. A raise goes only when a card is split and the words it cites leave the entry (0157); the entry and its pieces are then searched again.
  - The meaning search (decision 0048) compares each entry's own vector with the pack's short questions for the topic, and with the issue in the expert's words. It raises the closest entries to each question by rank, up to the number the pack gives; there is no cut-off score. A version confirmed while `focus_meaning` was off keeps the older whole-page search.
  - The rules search (decision 0048) reads the facts extracted from each entry. A result is compared only with the range printed on the page. A value or range that cannot be compared is raised. An entry with no fact of the kind a rule reads is searched for the rule's own names, and for its outcome words too when nothing at all was extracted from it.
  - Each search leaves a run record (`focus_route_runs`: ran, partial, failed, off). A search that failed is stated, not hidden. The sort is ready when its newest job finished and every search the version froze has a run record. A further sort of the same version is not ready either, so the final check and the spot check wait for it, but it takes no order away: `sorting_again` in the focus contract is true while it waits or runs, and the last finished order can go on being shown as being updated.
  - The AI read (decision 0048, T-07d, flag `focus_ai_read`) runs last, as its own job `read_focus_entries` queued when the sort finishes. It is given only the readable entries outside the must-read core that no other search raised, in calls sized by counted tokens (`focus_batches.py`). It can only raise. Every confirmed issue is asked about, at most ten in a request, and an entry is answered only when every group has. The server checks each entry on its own: exactly one result per issue, and each span two of that entry's words, in order, 40 words at most. A broken answer is asked for once more, a cut-off one splits the batch, and a wrong entry is asked about alone once; after that it is counted as not covered and its page is owed a read, never "no link". The job holds no case lock and carries on from the entries already answered. Before each call it stores which entries it asks about and counts the try, so two jobs on a case never ask about the same entry together, nor past two tries. Only a request that cannot have reached the model gives its try back. The sort is not ready while it is waiting or running.
  - The search rules are pack data (decision 0048). `focus_topics.yaml` may give a topic `trigger_groups` (all the words, in any order), `exact_abbreviations` (exact capitals, with words that must not follow or come before), `sub_queries` (each with its own count), and result, drug and appointment rules. For the whole pack it gives the cues for a negated, past or family mention and the closed list of reasons the AI may choose from. A topic no clinician has checked says `clinical_sign_off: awaiting`.
  - Codes and dated guidance depend on country and specialty, so they are in the overlay's `focus_codes.yaml`. Every line names its source and the days it applied, and is read as at the entry's own date; an entry with no date gets every line. Codes load only from a system marked `licence_confirmed`. The launch list is empty until a licence is confirmed, so the codes route is recorded as not run.
  - "Always shown" and "could not be read reliably" come from the pack's rules, not from the issues, so a registration page, an allergy list or a handwritten page is never put in "not matched" by default.
  - One "read" action on an entry records each page of its span in `page_reads`; a fact is still 423 until its page is recorded read (rule 3).
  - If scoring fails the reader falls back to page order with a notice (failure mode F132). A new focus version re-scores; earlier scores stay for the report.
  - The named expert checks a seeded sample from the not-matched pile (`focus_spot_checks`): a hundred entries, or the whole pile when smaller, and never one of the must-read core (decision 0048). It opens only when the sort is ready. An entry already drawn stays in the sample if a later sort of the same version raises it.
  - Marking one relevant can add a word. The words wait until every entry is answered and are then added together, so one check makes one new version, one sort and one fresh draw. The earlier check, with what it found, stays on record and is reported.
  - Before a person has read an entry's page, the groups tell them only which searches raised it and which of the expert's own confirmed words are on it. The reasons, the mention labels and the places on the page follow once the read is recorded (rule 3).
- **Clips (decision 0040).** A clip is cut on the server and kept sealed; the browser only sends where (fractions of the page as shown) and a name.
  - The picture is stored first, then the row is added, and the picture is removed again if the row cannot be added (failure mode F138): there is never a row without a picture.
  - Cutting records no read and shows no suggestion (rule 3 is untouched); it needs `page.read` to make, rename or remove and `case.view_content` to list or see.
  - A removed clip is hidden from the list but keeps its picture; deleting the case removes the clips and their pictures with it (purge order, 9015).
  - The name and the picture are never logged (rule 6).
  - The crop uses the turn the expert saw when drawing (`turn` in the request), so the box lands where it was drawn even if the page was turned afterwards; the box is stored with that turn as `rotation`, and the screen places marks by the difference between the turn shown and the turn stored.
  - A picture to cut from is refused (409, nothing to cut from) when it is over 25 million pixels or Pillow calls it a decompression bomb. All PDF page rendering and word reading in the API process share one PDFium lock (`app.core.pdf.PDFIUM_LOCK`), as PDFium is not thread-safe.
  - The clip image route never sends bytes it cannot prove: a missing key, a failed decrypt or a hash that differs is 404 (F143).
  - The browser keeps clip pictures as object URLs for one case: they are let go on leaving the case and when the session ends; the tray asks for the list again when the window gets focus or the tab becomes visible (events, no timer) and after a local save.
  - **Clips in an opinion (slice E).** A clip is placed between the paragraphs of an opinion by a `[[clip:n]]` marker alone on its own line; `n` is the place of the clip in `opinions.clip_refs` (`{clip_id, caption?}`), numbered from 1 in order of first appearance. Each saved version keeps its own `clip_refs` (`opinion_versions.clip_refs`, append-only as before).
  - A save is refused with 409 `clip_markers` (`reason` is `not_alone`, `unknown_marker`, `numbering` or `unused_ref`, with the `marker` of the first problem, and `problems`, every one as `{code, marker}`; S15 says each in plain words) or 409 `clip_unknown` (a clip of another case or no clip; only its place is returned, never an id). Only the named expert writes (rule 9).
  - Lint, the word count and the T-14b draft line skip marker lines; the AI never receives a clip, its picture or its marker (rules 1 and 7). `[[cite:n]]` is unchanged. `latest_opinions` hands slice F `clip_refs` beside `citation_refs`.
- **Which read opens a page (rule 3, focused review).** A page's facts open to a person when they have read, in this case, the picture its current words were read from (`app.current_read_page_ids`). A new picture shuts it again once its words are read from it; new words on the same picture do not. A read that names no picture version (made before 0250, or from the transcript alone) counts only while the page's picture is the backfilled one. A page with no words read is shut. What the named expert still has to read is `open_obligations`, and it can be trusted to be complete only when `ledger_state` says the case is reconciled.

### 10.4 Facts and citations

- **Stable identity.** A fact keeps its ID for life. Re-extraction adds new suggested facts and supersedes earlier **unverified** suggestions from the same page; verified facts are never superseded automatically.
- **Citations snapshot the fact.** A citation stores the fact's value and version at the time of citing. If the fact later changes or is rejected, the citation shows "changed since cited" and the final check fails until the expert reviews it.
- **A result is one row.** A result's name, figure and unit must be printed on one line or table row of the words it cites (`pipeline/result_rows.py`, by the words' places on the picture; which fields those are comes from the pack). One that joins two rows, or has a name and no value, is stored flagged "Please check"; a name or unit found on another figure's row is not stored with it.
- **Duplicates.** Facts on a page set aside as a duplicate appear only on the original.
- **Check when you cite (decision 0039; planned, flag `verify_at_cite`).** Findings show as highlights after the page is read. The expert checks a fact at the moment they cite it, in a dialog that shows the value beside the page picture and its source words; confirming calls the existing verify route, then cites. A suggested fact on a read page may be offered for citing and is marked "not checked" until then; a fact on an unread page is never offered; the server still returns `not_citable` for anything unverified (rule 2). Unchecked facts on the timeline and in lists carry the same visible mark. With the flag off, nothing changes.

### 10.5 Writing

- **Opinion history.** Every autosave keeps a version. Building a report names the versions used. Earlier versions can be viewed and restored, never edited.
- **Guidance table changes.** Guideline versions come from the overlay pack (ADR 0016); the table version is the overlay pack version and its `reviewed_at`. A case records the version it was shown; if a cited guideline's entry changes, the expert sees a notice.
- **Comments.** `comments` on a page, fact or paragraph, by case members. They never appear in reports. The screen warns that comments may be disclosable.
- **Concurrent editing.** Every editable resource uses optimistic concurrency (ETag / If-Match; 412 on a stale write) with a "which version do you want to keep?" prompt. This applies to all editable resources, not only opinions.

### 10.6 Reports

- **Snapshots at signing.** The signed version freezes copies of:
  - CV, declarations and signature image;
  - template and pack versions;
  - guideline table version, instruction versions and conflict answers.
  Later profile changes never alter it.
- **Numbering.** Drafts are numbered per case; served documents are named "Report 1", "Supplementary report 1", "Answers to questions 1", and so on.
- **Serving.** `report_servings` records each recipient, date and method; one served version can have several recipients (joint instruction). Deadlines use the service date on the party concerned; the expert can edit it.
- **Withdrawing a served report.** Never deleted. It is marked withdrawn with a reason through a supplementary statement, and stays locked.
- **Templates and signatures** may change between versions; snapshots keep the old ones.
- **A report stands only on pages still in the records (audit 16, PV-14, PV-15).** A citation to a page that is set aside (a confirmed copy, quarantined or replaced) or unreadable with no typing by the expert is not rendered (`[?]`), is not recorded, and fails the final check, which names the page. This holds for opinions and for the expert's own sections, and signing repeats it (409 `citation_problems`). The final check's `all_pages_read` also fails while a page that cannot be read has no typing, a page's reading failed, or processing of the records is still going (a job queued, running, or paused for the worker to resume; a job that failed for good does not count, its unread pages are caught by the page checks); a page set aside is not counted as unread. A draft is always built: the methodology appendix says how many pages were set aside, what was unreadable, whether processing was open and whether a file stated more pages than were found (a shortfall is shown, not blocking). The chronology lists undated entries (counted) and marks a date the expert entered.
- **Section history.** Each saved body of a report section is kept (`report_section_versions`) and the save is audited as `report.section_saved` (no words).
- **What I reviewed (decision 0039; built, flag `focus_filter` and the expert's choice for the case).** For a case with focused review on and a confirmed focus version the report gains a review-scope appendix: the records read in full and those read through an entry (from `page_reads.via`), those opened but not read (`page_pictures_served`), the records not opened, and apart from them the pages the computer could not read that nobody has typed in and the expert has not read, the issues and words used (the focus version) and the spot-check result (not yet checked, nothing to sample, the whole pile, or a sample chosen at random; a check smaller than intended, because pages set aside left too few entries to draw, says how many it was meant to cover), followed by an AI-use statement. A page only suggested as a copy is not set aside (`core/contracts/set_aside.py`), though the screens list it with the copies: it and its entries stay in every total and in the entries to read in full, and the appendix (and the methodology note) says how many of them there are, when there are any, but not who suggested them (the software or an assistant). One figure is the exception: the appendix's count of pages with no facts listed gives the bundle screen's figure (WRONG-006), and that screen does not list a copy the software suggested (WRONG-008), so the count leaves such a page out and the next sentence says how many it left out and that their entries are still counted; a copy only a person suggested stays in the count. The appendix is a generated section (`review_scope`, in `report_paragraphs`, no new table) built by the worker beside the methodology note from the report's words (`report/words.py`, no rule or party name in it); the focus data comes only through `core/contracts/focus.py` (`focus_issues`, `accepted_terms`, `spot_check_outcome`) and the read log. The final check `all_pages_read` is replaced for such a case, in its place in the list, by `core_read_in_full` (below), `review_scope_stated` (the appendix is present and says what the read log, the focus and the spot check say now, word for word; otherwise "build again") and `spot_check_done` (a draw row exists for the current version and every drawn entry is answered; no entries drawn counts as done, but a draw below a hundred entries while entries that can be seen are still undrawn does not); `review_scope_stated` also keeps the unreadable-page (S10) and records-still-processing (S07) guards of `all_pages_read`; a case without a focus version keeps `all_pages_read` as it is. The report never says every page was read unless every page was. Focused review is evaluated for the case, not the viewer (`core/contracts/focus.on_for_case`: `app.case_expert_flag` for the named expert, migrations 0612 and 0613, the job branch for the worker role only, and the choice saved on the case); with the flag or the choice off after a build, no stale appendix is shown unless the report is served (a served report keeps exactly what was sealed), `all_pages_read` returns and a new build is asked for.
- **What a focused report must show before signing (decision 0048; built, same flag and choice).**
  - `core_read_in_full` passes only when the named expert has read the page of every must-read entry (pages set aside left out). An entry the sort never reached (made after it) is in no pile, so it counts as must-read here. A page whose entries could not be listed (and that is not set aside) has no entry to be in the core, so it is must-read as well: the check fails until the named expert has read it in this case (code `pages_unlisted`), and the appendix still lists it. Reading the page in another case with the same records does not count. It links to at most 50 pages and gives the true number of entries. It never passes while the sort is running (code `sorting`), after a failed sort, or for a version sorted before searches were recorded or one with no must-read period set by the expert, whatever a later sort recorded (code `sort_again_needed`, fix: confirm the issues again). Signing re-runs it.
  - `spot_check_done` needs a draw of a hundred entries, or of every entry that can be seen in the not-matched pile (compared entry by entry, so new entries in a pile of the same size do not pass). The must-read core is not in that pile. A finished check of the old five does not pass (`sort_again_needed`) but is still stated in the appendix. Words found during the check and not yet applied also fail it (`words_waiting`): applying them makes a new version with a fresh draw.
  - The appendix (`report/scope_facts.py`) also states: the must-read period and why each entry was in the core; entries opened and not opened, by type and by year; how each search went; every earlier version's spot check; what a sample does not show; and that a computer set the reading order. It holds counts and dates only: no percentage and no claim about how well a search works. It names AI as a search only when the AI search ran.
  - Beside the searches the appendix says what the software could not read reliably (`report/scope_unread.py`), with the figures the screens show: the pages with no facts listed (not read properly, and nothing to list: the bundle summary's `no_facts`) and the entries in the group "Could not be read reliably" (`counts.unreadable` of `GET /entries`). It says they are about Avodeck's reading, not the expert's, and that pages set aside are left out; the pages the computer could not read, that nobody has typed in and the expert has not read, stay a separate line that says so. A count of none is left out, and nothing is said of entries before they are sorted. `test_report_unreadable_counts.py` checks both figures against those endpoints.
  - A search that failed or did not run is stated and does not block signing. A signed or served report keeps the appendix it was sealed with.
- **Pages the named expert still has to read (focused review; built, flag `FOCUS_OBLIGATIONS`, off by default).** With the flag on, the final check also has `obligations_read`, after the check of what was reviewed; both must pass, so the stricter wins. It names each page with an open obligation once, by number only (never the origin, issue or grade of a page not yet read), and passes when none is open. While the case is not reconciled (`ledger_state`: no ledger row, never reconciled, pages left over, or a pipeline run finished since; an empty list of obligations proves nothing) it is `not_run` with code `still_checking`, the screen says "Still checking the pages", and the other check decides. Signing runs it again, and a new obligation, a read or a reconciliation after a stored run puts that run out of date. The check stores nothing of its own and reads the obligations only through `core/contracts/review_obligations.py`.
- **Clips in the report (decision 0040).** A placed clip is `[[clip:n]]` alone on a line of a section's text; `clip_refs[n-1]` names the clip and an optional caption (`app/core/contracts/clips.py`).
  - Saving a section checks the markers and the clips (409 `clip_markers` with `problems`, 409 `clip_unknown` with the position). The `problems` list is `{code, marker}` with `code` one of `not_alone`, `unknown_marker`, `unused_ref`, `numbering`; the screen gives each its own plain sentence. A clip taken off the tray since still prints.
  - The build numbers figures 1, 2, 3 across every section and opinion in the order they print, opens each picture from its sealed file (`clip_image` in the contract fails closed) and puts it in the Word and PDF files with its caption and its name and page. The wording ("Figure n", with or without the expert's caption, and the page part) comes from the jurisdiction pack, `report.yaml` `figure_wording` (`figure`, `figure_caption`, `figure_page`, with `<n>`, `<caption>`, `<label>`, `<page>`), read through `Pack.figure_wording()`. The figure count counts only pictures that opened. A clip that cannot be opened prints `[?]` and takes no number. An expert's own caption is kept out of every AI input (T-17 reads no figure paragraph).
  - The worker reads clip rows through the security-definer function `app.clip_rows` (0614), not the table. `report_builds.clips` keeps each figure's number, clip, picture hash, page, region and place, and each unresolved marker with its reason (`missing`), plus each figure's paragraph place (`para_no`): no captions, no words.
  - The final check gains `clips_resolve` (failed: a picture cannot be opened or is not the one printed) and `clips_read` (warning, never a block: a picture is cut from a page the named expert has not read) only when the latest build has clips.
  - Signing opens every printed picture again and refuses with 409 `clip_unavailable` if one is missing or its hash differs (the message names no clip); the signed snapshot keeps the figures (kind `clips`, no captions). Signing keeps its database connection while it reads the pictures: releasing it would commit and drop the signing locks.
- **Rows of a locked version.** The paragraphs, citations, snapshots and build row of a locked, served or withdrawn version cannot be changed or deleted (409 `locked`); only the case purge removes them.
- **The AI screening in the report** (flag `FOCUS_OBLIGATIONS`, focused review only). The "What I reviewed" appendix gives one line for each obligation: why the page had to be read and the named expert's read that satisfied it, with its time, or that it was moved or closed. A page not yet read is its number only. It also gives, by page number, the pages with a current `may` that the expert neither read nor opened, and the pages an earlier screening marked `clear` and the final one did not (in the files the expert signs, only those they have read); it says when the list of obligations was not complete (`ledger_state`); and, only where the pack's `clear_share_warning` is set and passed, how many of the screened entries were marked `clear`. A current answer is the latest about the focus version confirmed last, for an entry that still exists on a page not set aside, about words that have not changed. Which issue a `may` page is under is not in the files the expert signs, because they can be read before the page is: signing keeps a second copy with the `may` pages by issue (snapshot `screening_appendix`), which is shown only once the version is served. Neither copy changes after signing. The sign-off screen gives the count and page numbers of the unopened `may` pages and the share warning, to the named expert only; neither blocks signing. Where the pack requires `may` pages to be read, they are among the pages still to read instead.

### 10.7 Court

- **Court directions override pack defaults.** The expert records each direction (`court_directions`: date, reference, text, deadlines created). Deadline history (`deadline_changes`) keeps every extension and its source. A stay puts the case on hold.
- **Hearings.** `hearings` (type from the pack: trial, case management, inquest; start, end, venue, status scheduled/adjourned/vacated/heard). Multi-day hearings and adjournments keep their history. Trial packs and offline packages are built for a hearing, and are marked stale when new material arrives after they were built.
- **Settlement and reopening.** Settled cases can be reopened before deletion (state machines). Retention restarts from the latest settlement.
- **Written questions come in rounds.** `written_question_rounds` (received on, from which party, deadline). Answers per round become a served document; the jurisdiction pack says whether answers form part of the report (England and Wales: yes).
- **Expert meetings:**
  - Any number of participants (`expert_meeting_participants`: name, discipline, side, on Avodeck or not).
  - Agendas are versioned (`agenda_versions`).
  - Drafts exchanged outside Avodeck are imported as new versions with differences shown.
  - A document signed outside Avodeck is uploaded and recorded as `signed_external` with its hash.
- **Court bundles are versioned.** A re-issued bundle supersedes the previous one. Each version has its own concordance; the trial pack uses the latest confirmed one. Supplementary bundles are separate bundles with their own section prefix.
- **Expert evidence not permitted, or expert discharged:** case status `withdrawn` with that reason.

### 10.8 Money

- **Who issues invoices.** The organisation that owns the case, or the expert for personal cases. Each issuer has its own name, address and tax registration number, and its own gap-free invoice numbering.
- **Sent invoices are immutable.** Corrections are credit notes.
- **Payment status** is recorded by the expert (unpaid, part-paid, paid, written off). Each payment is its own row (`invoice_payments`); the paid amount is their sum, never more than the total less credit notes, and the status follows the sums. Writing off needs step-up. Overdue reminders are optional.
- **The invoice keeps its issuer.** The tax rate, name, address and tax number are copied onto the invoice when it is drafted; the PDF uses only those.
- **Fee caps** (compensation schemes, later) come from the case-type pack.
- **Avodeck's own subscription** is billed per organisation (seats) through Stripe and is separate from expert invoices.

### 10.9 System

- **Jobs:**
  - one job that changes a case runs at a time per case (others queue);
  - interactive work runs before batch work;
  - the expert can cancel bundle processing, which stops cleanly at a page boundary;
  - a job that fails three times goes to a dead-letter queue with an alert;
  - every job records the code version that ran it.
- **Scheduled jobs** run keyed by date ("deadline reminders for 2026-10-16"), so a missed run catches up exactly once. Deadlines are evaluated in the court's timezone as dates, so clock changes cannot move them.
- **Notifications.** `notifications` plus preferences per person per organisation; in-app and email channels; daily digest optional. A bounced email shows an in-app banner. Emails never contain patient data.
- **Feature flags** are scoped global, cell, organisation or person, and evaluated on the server.
- **Idempotency.** Creating, sending, serving and signing accept an `Idempotency-Key` header; a repeat returns the first result.
- **Search and embeddings** store the model that produced them. A model change triggers a re-index job; queries use only current rows.
- **Audit log versus deletion.** When a case is deleted:
  - its content goes, and its audit rows are kept unchanged as pseudonymised metadata for 6 years for security: they hold only IDs, short codes and hashes, and the IDs of deleted case data point at nothing (ADR 0015);
  - `page_reads` and `fact_verifications` are deleted with the case, but the final hash of each chain is written on the deletion certificate.
- **Legal hold.** `legal_holds` (case, reason, set by, until) blocks deletion; the retention job skips held cases and notifies the expert. Holds are set by the named expert or an organisation owner (step-up).
- **Deletion ledger.** Every deleted case ID is kept in `deletion_ledger`. After any backup restore, the ledger is re-applied before the service reopens, so restored backups cannot bring deleted cases back. The deletion job removes rows through `app.purge_case(case_id)` (in `PURGE_ORDER`, `api/app/core/contracts/case_tables.py`), which keeps the case row as a tombstone and the audit rows unchanged: they hold IDs and short codes only, and the hash chain covers every column, so rewriting them would break it.
- **Keys.** KMS keys rotate yearly (automatic); data keys are re-wrapped when next used.
- **Monitoring data retention:** logs 30 days, metrics 13 months, error reports 30 days.
- **API and package versions.** The API is `/v1`; breaking changes go to `/v2` with an overlap period. The frontend and API stay compatible one release apart. The offline package format is versioned; older apps refuse newer formats with a clear message.
- **Migrations.** Expand, migrate, contract; workers drain before the contract step.
- **Rate limits** per person and per endpoint (`API_RATE_PER_MINUTE`, default 600, 0 is off; 429 `slow_down` with `Retry-After`), kept in `rate_limit_hits`; and at most three open event streams per person (`API_MAX_STREAMS_PER_PERSON`, 429 `too_many_streams`), counted in each API process. Per organisation limits are not built (`docs/decisions/deferred.md`).

### 10.10 AI

- **Models.** Model IDs are pinned per cell with a version. When a provider announces a retirement: evaluate the replacement on all eval sets, then switch at a release. Earlier outputs keep their recorded model ID.
- **Prompts** are versioned in config and can be rolled back without a deploy.
- **Ground truth.** Changes to `evals/**/expected/` need sign-off by a clinician reviewer (CODEOWNERS). Real de-identified samples, only with consent, live in a private evaluation store outside the repository.
- **Drift.** Weekly rejection rates per AI task per pack combination; an alert fires when the rate rises 5 points above baseline.
- **No training on customer data.** Verification outcomes are used only as aggregate quality measures.
- **Fail closed.** No fallback to another region or provider.
- **Search words from the model (decision 0039, flag `focus_ai_terms`).** T-06c returns a short list of search words for one issue, from the issue wording only after identifier stripping. No prose, no reasons, no opinion. The expert ticks each word; an unticked word is never used; a word is never a fact and is never cited. If the model is unavailable the pack's words and the expert's own are used.
- **The AI read of what no search raised (decision 0048, flag `focus_ai_read`).** T-07d returns, for each entry, a grade and a reason from closed lists and the ids of the words that carry it. It has no text field, so it can hold no summary, conclusion or opinion. It can add an entry to those the expert reads first and can never remove, lower or hide one, or satisfy a check. If the model does not answer, the entries are counted and stated as not covered by this search.

### 10.11 Packs

- **Lifecycle:** draft → approved → active → deprecated → retired. Approval records the named legal or clinical reviewer and date in `pack.yaml` (`approved_by`, `approved_on`); production cells refuse unapproved packs.
- **Version pinning.** Cases pin pack versions at creation:
  - patch versions (x.y.Z, corrections) apply to unserved cases automatically, with a notice;
  - a correction marked `mandatory_update: true` (e.g. statement-of-truth wording) applies to all unserved cases and blocks signing until the expert acknowledges it;
  - minor and major versions apply only to new cases unless the expert opts in;
  - served reports never change.
- **Pack text is translatable** through i18n keys and locale files.

### 10.12 Data protection

- **Requests from the subject** (access, erasure) are forwarded to the controller (expert or organisation) within 2 working days. Avodeck provides the export. Erasure is the controller's decision and is subject to legal hold and court duties.
- **Breaches.** Avodeck notifies controllers without undue delay (target 24 hours) so they can meet the 72-hour duty.
- **Sub-processor changes:** 30 days' notice to controllers.

### 10.13 Using the product

- **Devices.** Sessions are per device; people can list and revoke them. The same case can be open in several tabs; optimistic concurrency (10.5) prevents silent overwrites.
- **Printing.** Key screens have print styles. Printed page images carry the case label and page number.
- **Screens for these rules** are on the canvas (`docs/spec/design-canvas.md`; file codes are the master numbering): organisation and members (`S27-OrgMembers`), account and security including devices, backup codes, message preferences, custodian and closure (`S28-Account`), court orders and hearings (`S29-CourtOrders`), not this patient's record (`S30-NotThisPatient`), and pause deletion on close the case (`S26-Close`). Existing boards show the other behaviour changes.

### 10.14 Phase-gate re-audit

Before the MVP, before each phase and before each new country or specialty, re-run `scripts/check_spec.py` and the behaviour audit questions (`.claude/skills/slice-brief/SKILL.md`, behaviour section) over anything added since the last gate.
