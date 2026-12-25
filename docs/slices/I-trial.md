# Slice I: Trial

Owner: Claude session, branch `slice/i-trial` · Phase: 3 · Migrations 0900–0999

## Goal
The expert prepares the joint statement with the other expert, with deviations from their served report flagged. They map every page they cited to its new number in the trial bundle, build a large-print trial pack, and take an encrypted, read-only offline copy into the witness box, where searching works with no connection.

## Screens
- 22 Joint statement (`S22-JointStatement`): meeting type and wording from the pack
- 23 Trial page numbers (`S23-TrialPages`): pack label "trial bundle"
- 24 Trial pack (`S24-TrialPack`)
- 25 In the witness box (`S25-Lookup`): offline
- Today cards: registers "joint statement to sign by" and "trial pages to confirm"

## Endpoints (architecture 5.2)
- `POST /v1/cases/{id}/expert-meetings`; `POST …/{meeting_id}/agenda` → 202; `GET …/{meeting_id}`; `PATCH /v1/cases/{id}/agenda-items/{item_id}`; `POST …/{meeting_id}/prepare`; `POST …/{meeting_id}/send-for-signature` 🔒 (MVP of this slice: download for signing); `POST /webhooks/esign` (signature-verified)
- `POST /v1/cases/{id}/court-bundles` → 202; `GET /v1/cases/{id}/concordance?status=`; `PATCH /v1/cases/{id}/concordance/{row_id}`; `GET …/concordance/export?format=pdf|csv`; `POST …/concordance/tell-instructing-party`
- `POST /v1/cases/{id}/trial-pack/check-new`; `PUT /v1/cases/{id}/trial-pack/settings`; `POST /v1/cases/{id}/trial-pack` → 202; `GET …/trial-pack/latest`; `GET …/trial-pack/latest/download`; `GET …/trial-pack/notes`; `PUT …/trial-pack/notes/{note_id}` (tell / leave out); `PUT /v1/cases/{id}/readiness-replies/{question_no}`; `GET …/trial-pack/preview` (exact per-section page counts and readiness sheets built from the agenda items and the served report; each sheet carries `pack_page_no`, and the preview the `case_label`, for the sheet footer). Meetings carry `sign_rule_phrase`/`send_rule_phrase` (pack `deadlines.yaml` `phrase`) and agenda items `served_text`. The offline copy (format 1, still encrypted) also carries `case_label`, `source_types` (key, label, colour from the pack) and each fact's `source_type`, so the witness box bar reads "<case> · Trial" and results are coloured by record source
- `POST /v1/cases/{id}/offline-packages` 🔒; `GET …/offline-packages/{pkg_id}/download` 🔒; `GET …/offline-packages/{pkg_id}/status`; `DELETE …/offline-packages/{pkg_id}`

## Tables owned
`expert_meetings`, `agenda_items`, `court_bundles`, `concordance`, `trial_pack_settings`, `trial_packs`, `offline_packages`, `readiness_replies`, `trial_notes` (plus `expert_meeting_participants` and `agenda_versions`).

## Worker jobs
- **`match_trial_bundle`:**
  1. Azure DI Read on the trial bundle (thousands of pages).
  2. For each page the expert cited or read, find its trial page: perceptual hash on the image, MinHash on the text, then sequence alignment for runs.
  3. Score each match. Low scores go to the expert. Pages with no match are listed as missing.
- **`build_trial_pack`:** WeasyPrint or Typst PDF at 14–16 pt with the sections chosen:
  - served report with trial page numbers substituted;
  - chronology of verified facts;
  - joint statement;
  - written answers;
  - legal tests from the pack;
  - optional guidance labels.

  The PDF is hashed.
- **Offline package:** a SQLite database with FTS5 containing the served report, answers, joint statement, verified facts (text, old page and trial page) and the concordance. It is encrypted with a key released once at download, stores an expiry date, and is checked for revocation whenever the device is online. It contains no AI, no page images unless the expert opts in, and is read-only.

## AI tasks (architecture 6.3)
| Task | Model | Output | Check |
|---|---|---|---|
| T-22a Agenda items | Azure DI + Sonnet 5 | Same schema as T-06 | Code decides what an item is: one unbroken run of the agenda's own words, after its printed number, to the next item or sentence end; numbers not copied are kept (`unread_numbers`); expert confirms |
| T-22b Prefill from served report | bge-small + Sonnet 5 | `{agenda_id, paragraph_ids}` | Code inserts the verbatim text; the expert edits |
| T-22c Deviation check | Opus 5.5 | `{status: consistent\|changed\|unclear, reason}` | "Changed position" warning; the expert records the reason (a change of opinion also creates a G `report_changes` row) |
| T-23 OCR | Azure DI Read | Words | — |
| T-24 Nothing new on the day | bge-small + Sonnet 5 | `{sentence_index, source: {document, paragraph_id} \| null}` | A source counts only if the sentence is a whole sentence of it (code); unsourced notes flagged; a sentence the answer left out is "could not check"; the expert decides |

## Contracts
- **In:** the served version and citations (F), positions and supplementary versions (G), `citable_facts()` (B), page-read log (B), pack meetings, deadlines and legal tests (foundation).
- **Out:** the trial pack and offline package. H deletes and revokes them on close.

## Acceptance tests (write first)
- [ ] Creating a joint statement meeting sets deadlines from the pack's `meetings.yaml` (`gb-eaw`: sign within 7 days of discussion, send within 14 days of signing) with `rule_ref`.
- [ ] The document includes the pack's standard declarations verbatim.
- [ ] T-22b inserts served paragraphs verbatim by code. The AI returns IDs only (schema test).
- [ ] The planted agenda item where the draft says "probably would have been diagnosed" against the served "more likely than not ... not diagnosed" is flagged `changed`. The expert must record a reason before preparing the document.
- [ ] `send-for-signature` needs step-up. The e-sign webhook rejects a bad signature, and on success stores the certificate and hash and sets `signed`.
- [ ] Synthetic trial bundle (re-ordered, re-paginated, with 3 cited pages removed and 5 re-scanned at lower quality): every cited page is matched, or listed as missing, with the right trial number. The 3 removed pages appear as missing. The re-scanned pages match with a lower score and are queued for confirmation.
- [ ] The concordance exports to PDF and CSV. "Tell the instructing party" (pack label "Tell the solicitor") lists the missing pages with no patient identifiers.
- [ ] The trial pack PDF uses trial page numbers wherever a cited page has a confirmed match, and the old number marked "not in trial bundle" where it doesn't (page 214 in the fixture).
- [ ] Minimum font size in the trial pack is 14 pt (checked by parsing the PDF).
- [ ] T-24 flags a planted note sentence that appears in no served document.
- [ ] Offline package: creation and download need step-up, download works once, and the file is encrypted (no readable text in the bytes).
- [ ] After `expires_at`, the screen 25 shell refuses to open it. After revocation, it refuses at the next online check.
- [ ] Screen 25 search returns "x3/52" from page 118 in under 300 ms with the network disabled (Playwright offline mode).
- [ ] No request leaves the device on screen 25 except the revocation check (network log in Playwright).
- [ ] Screens 22–25 pass Playwright + axe and match their canvas boards.

## Behaviour rules this slice must build (architecture 10, 5.4)

These came out of the behaviour audit and are in scope. Each bullet is an acceptance test to write first. Permissions come from `docs/spec/permissions.md`; scenarios from `docs/spec/scenarios.md`.

**Test inputs:** synthetic files in `bundles/synthetic-mrs-a/inputs/` (built by `make eval-data`), expected results in `evals/gb-eaw/clin-neg-breach/general-practice/expected/inputs.json` under `agenda_v2`, `court_bundle_v2`.

**Extra tables owned:** `expert_meeting_participants`, `agenda_versions`.

**Extra endpoints:** `GET/POST /v1/cases/{id}/expert-meetings/{meeting_id}/participants`, `GET/POST /v1/cases/{id}/expert-meetings/{meeting_id}/agenda-versions`, `POST /v1/cases/{id}/expert-meetings/{meeting_id}/signed-external`, `POST /v1/cases/{id}/court-bundles/{bundle_id}/supersede`.

- [ ] Meetings take any number of participants, on Avodeck or not
- [ ] A new agenda version shows differences and moves out-for-signature back to draft
- [ ] A document signed outside Avodeck is recorded as `signed_external` with its hash
- [ ] A re-issued court bundle supersedes the old one with a new concordance; trial packs use the latest confirmed version and old packs go stale (S12, F35)
- [ ] Trial packs and offline packages are built per hearing; offline packages carry `format_version` and older apps refuse newer formats

## Rules that apply
1, 2, 4 (screen 25 is the allowed exception), 6, 7, 8, 9, 10, 11 from the root `AGENTS.md`.

## Out of scope
Supplementary reports (G), deletion of packages on close (H calls our revoke), live courtroom features beyond offline search.

## Definition of done
Root checklist, plus: on staging the synthetic case produces a signed joint statement, a confirmed concordance, a trial pack and an offline package that works in airplane mode.

## Scope notes (first build)

- The witness-box copy (S25) is kept on the device in IndexedDB, still sealed (`web/src/capabilities/trial/witnessBoxStore.ts`, the only module the foundation storage guard and eslint allow IndexedDB in). It outlives a page load; removing it or opening it past its end date deletes it. Browsers with no IndexedDB keep it in memory.
- The copy opens only with a PIN (at least 6 numbers) the expert chooses at download: the released key is wrapped by a key made from it (PBKDF2-SHA256, 600,000 rounds, random salt) and only the wrapped key and salt are stored. Five wrong PINs wipe the copy. The PIN is never sent or kept, so a forgotten PIN means making a new copy.
- When online, S25 calls only the status check and wipes the copy on revoked, expired or 404; offline or on a network failure it keeps the copy. H's close does not yet revoke offline packages (logged in cross-slice).
- Ports onto G (`ports.py`) follow G's shapes: one `ReportChange` per paragraph (`served_version_id`, `paragraph_id`, `kind`, `old_text`, `new_text`, `reason`); written answers as rounds with `answers_version_id`. The `G…` adapters reach G through `core/contracts` (`hearings`, `written_answers`, `report_changes`): packs and copies bind only to a scheduled hearing of the case; served answers go in the pack and the offline copy round by round (S11); a noted changed position adds G `report_changes` rows.
- Freshness (S10, F35): packs and copies store what they were built from (migration 0902) and read as stale, with a short reason, when the hearing is adjourned or changed, pages are added, something newer is served or the court bundle is re-issued (`freshness.py`, `core/contracts/trial_freshness.py`). Screen 24 shows the reason for the pack and for each copy; making it again gives a current one.
- Offline screens are exported as `trialOfflineRoutes` and mounted outside the signed-in guard by the foundation's `offlineRoutesFrom` convention (any capability export ending in `OfflineRoutes`).
- Sending for signature returns the prepared statement and a signing reference; a copy signed elsewhere comes back through `signed-external`. The e-signature provider itself is not wired yet.


## Design pass (S22-S24)

S22-S24 now follow their boards. New server parts: `pages` on each agenda item, `source_type`/`document_date` on each concordance row and `replaces_received_on` on the bundle, a `readiness` pack section (one page per question) and the preview endpoint above. Also built (migration 0901): the expert's reply on each readiness sheet (`readiness_replies`, printed in the pack), the Tell / Leave out choice on a sentence found in nothing served (`trial_notes`, the choice is only recorded, nothing is sent), "told" remembered on the court bundle (`missing_told_at`), exact per-section page counts (`trial_packs.section_pages`, the preview counts by the same render) and the "Built for the trial from" line (from the pack's `created_at`).

## Security audit step 14 (AI)

Audit tests: `api/tests/security/test_trial_ai_agenda.py` (findings T-01 to T-11; failure modes F98 to F102). The model-calling routes (agenda upload, position change, check-new) share a per-person limit of 30 a minute (`common.limit_model_calls`). Left for the screen: a notice on S22 when an agenda version has `needs_check` (needs the regenerated client).

## Security audit 16 (document provenance)

Audit tests: `api/tests/security/test_trial_provenance_integrity.py` (PV-16a to PV-16e, PV-18; failure modes below). When the matcher gives two pages one trial page the better match keeps it and the other keeps its row as missing. An OCR call with no region in the cell config is refused (`ConfigError`), never recorded under a placeholder. The concordance CSV export is unchanged in its body and sends `X-Court-Bundle-Id`, `X-Court-Bundle-SHA256` and `X-Content-SHA256` (hash of the CSV bytes). A trial pack and an offline copy are checked against their stored hash at download (409 `hash_mismatch`; a good pack download sends `X-Content-SHA256`). The offline copy stays format version 1 and gains a `sources` block (court bundle id, hash and version; report version id, number and hash; pack versions; built at): a reader that does not know it ignores it. Migration 0904: a trial page number is held by one page of a court bundle (409 `trial_page_taken`) and `concordance_history` (append-only by a trigger as well as grants; deleted only with its row, bundle or page) keeps every earlier mapping (number, method, score, confirmed; who, when) with a `trial.concordance_changed` audit row. The OCR calls of `match_trial_bundle` and `read_agenda` write `ai_calls` rows (API version, region, job). Not done: the concordance CSV does not yet name its court bundle (PV-16e): `test_trial_concordance.py` fixes the header and row count; a decision is needed. An offline copy is built in the request, so it has no job id (its `report_version_id` and `court_bundle_id` say what it was built from).

## Before serving (UX audit, U-012 and U-056)

`GET …/expert-meetings` and `GET …/trial-pack/latest` carry `served`. While it is false, S22 and S24 say the report must be served first and link to it (no set-up form, no build button), and `POST …/expert-meetings`, `POST …/court-bundles` and `POST …/court-bundles/{id}/supersede` are refused with 409 `not_served`. S23 then says the report comes first and offers no upload (it reads `served` from `GET …/trial-pack/latest`); S25 with no copy on the device says a copy needs the served report. Each meeting also carries `send_caption`, the server's words for both pack periods behind `send_by`.

S22 names "your served report" only when it is true (QA audit, 25 December 2026). Positions are filled in once, when the agenda is read, from the report served at that moment; a question kept from an earlier agenda version keeps its position, so nothing is filled in by serving later. A meeting can be there with nothing served (the served report was withdrawn, or the meeting was set up before the 409 above existed). While a position is blank and the reader can edit, the screen says so ("Type them in yourself"). With none blank: the board's words when a report is served and every position has a match in a report, else the date only (the server drops the match when a position is edited after its report was replaced or withdrawn). Only someone who can add the agenda is told to add it. A changed position with nothing served now speaks of "the report you served before".
