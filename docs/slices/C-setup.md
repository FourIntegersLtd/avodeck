# Slice C: Case setup

Owner: Claude session, branch `slice/c-setup` · Phase: MVP · Migrations 0300–0399

## Goal
The expert sets up their profile once, then for each case enters the details, declares conflicts, records oral instructions, and confirms the exact questions they've been asked, pulled from the letter of instruction.

## Screens
- 02 Your expert profile (`S02-Profile`)
- 04 New case (`S04-NewCase`): case details and oral instructions (uploads from foundation)
- 05 Before you start (`S05-Conflicts`)
- 06 What you've been asked (`S06-Questions`)
- Today cards: registers "questions to confirm" and "profile incomplete" via `NeedsYouItem`

## Endpoints (architecture 5.2)
- Profile: `GET/PATCH /v1/me/profile`; `GET/POST /v1/me/roles`, `PATCH/DELETE /v1/me/roles/{id}`; `GET/POST/DELETE /v1/me/training[/{id}]`
- Template: `POST /v1/me/template/file`; `PATCH /v1/me/template/mapping`
- `GET /v1/new-case/template?organisation_id=` (S04): `{required_template_id, locked}` from `org_policy()`; members only, else 404
- `GET/PUT /v1/me/declaration`; `GET /v1/jurisdictions/{code}` (fixed wording from the pack, foundation-owned)
- Signature: `POST /v1/me/signature`; `GET /v1/me/signature/image`
- `GET /v1/me/stats/balance?months=12`
- `POST /v1/cases/{id}/prefill` → 202; `GET /v1/cases/{id}/prefill`; `PATCH /v1/cases/{id}/prefill/{suggestion_id}` `{decision}`; `PUT /v1/cases/{id}/oral-instructions`
- `GET/PUT /v1/cases/{id}/conflicts`
- `GET /v1/cases/{id}/questions`; `PATCH /v1/cases/{id}/questions/{q_id}`; `PATCH /v1/cases/{id}/assumptions/{a_id}`; `POST /v1/cases/{id}/questions/confirm-all`; `POST /v1/cases/{id}/questions/read-again` → 202
- `POST /v1/cases/{id}/instructing-party-notes/draft`

## Tables owned
`expert_roles`, `expert_training`, `report_templates`, `declarations`, `signatures`, `case_instructions`, `conflict_answers`, `assumptions`. Fills the `questions` contract table. Chunk B added `conflict_declarations`, `case_withdrawals` (0320), `instruction_extractions` (0330), `prefill_suggestions`, `prefill_runs` (0340); the review fixes added `conflict_answer_history` (0370); all registered in `core/contracts/case_tables.py`.

## Worker jobs: `extract_questions`, `prefill_case`
`extract_questions`: OCR the letter of instruction (T-07a kit) → `pii.strip` → **T-06** → exact-substring check → `questions` and `assumptions` rows with status `suggested`. Queued by `POST /instructions` when a document is attached.

No letter is read (T-06 or T-04) until the person the case is about is named; saving the name queues both (R4-11, rule 7).

`prefill_case` (chunk B): OCR the latest letter → `pii.strip` → **T-04** → checks (a name is exactly the cited words; a key is one of the pack's; a due date is written out in the cited words, read with the pack's date order and language) → `prefill_suggestions` (encrypted) waiting for the expert. Accepting only records the choice; the case changes when the expert saves the screen 04 form.

## AI tasks (architecture 6.3)
| Task | Model | Output | Check |
|---|---|---|---|
| T-02 (optional) | Sonnet 5 | heading → report section map | expert confirms |
| T-04 (optional) | Azure DI + Sonnet 5 | `{instructing_party_name, instructing_party_type, party_role, due_date, court_track?}` with `word_ids` | expert confirms each field |
| T-06 | Azure DI + Sonnet 5 | `questions[{number, text_verbatim, word_ids, para_ref, kind, outside_expertise, reason}]`, `assumptions[]` | exact substring of the letter; expert confirms each |
| T-DICT | Azure Speech (foundation kit) | oral instructions transcript | expert edits |

## Contracts
- **In:** foundation auth, uploads, jobs, AI kit, dictation kit.
- **Out:** confirmed `questions` (used by D, E, F, G), expert profile, roles and template (F), signature (F), declaration (F), conflicts text (F).

## Acceptance tests (write first)
- [x] Roles store date ranges; conflicts screen warns when no role in the expert's specialty (settings from the specialty pack) covers the case period (2024-02-01 to 2024-09-30 in the fixture, from `evals/.../expected/case.json`)
- [x] Uploading the fixture `.docx` template stores the original unchanged (same SHA-256) and returns its heading map
- [x] Declaration can be edited until the expert's first report is served, then returns 409
- [x] The statement of truth and declaration wording shown come from the `gb-eaw` pack and cannot be changed by the expert
- [x] Drawn signature PNG and photo upload both store; background removed; served only through the API
- [x] T-06 on the fixture letter returns 4 questions and 1 assumption whose text is an exact substring of the letter with correct `para_ref`
- [x] A recorded T-06 response that paraphrases a question is rejected
- [x] Question 4 (causation) is flagged `outside_expertise` because the case-type pack marks causation as usually outside the general-practice specialty
- [x] Writing cannot start (409) until `confirm-all` has been called; edits keep the original text
- [x] Conflict answers generate the declaration paragraph; "Yes" answers require detail
- [x] Balance stats return defendant/claimant/joint counts for the last 12 months
- [x] Oral instructions save as a dated record from dictation or typing
- [x] Prefill suggestions (T-04) are never applied without the expert confirming
- [x] Screens 02, 04, 05, 06 pass Playwright + axe and match their canvas boards

## Behaviour rules this slice must build (architecture 10, 5.4)

These came out of the behaviour audit and are in scope. Each bullet is an acceptance test to write first. Permissions come from `docs/spec/permissions.md`; scenarios from `docs/spec/scenarios.md`.

**Test inputs:** synthetic files in `bundles/synthetic-mrs-a/inputs/` (built by `make eval-data`), expected results in `evals/gb-eaw/clin-neg-breach/general-practice/expected/inputs.json` under `instruction_version_2`.

**Extra tables owned:** `case_parties`, `case_instructing_parties`, `case_links`, `case_instructions` (oral wording), `case_subject_keys` (migration 0310), `case_subject_identity` (the subject's name, other names and date of birth, sealed; migration 0396, ADR 0026). `instruction_versions` is a foundation table (0019) that this slice fills. Screens for `case_members` (table from foundation).

**Extra endpoints:** `PUT /v1/cases/{id}/subject/identity` (named expert only; sealed, never returned), `GET/POST /v1/cases/{id}/members`, `DELETE /v1/cases/{id}/members/{member_id}`, `GET/POST /v1/cases/{id}/parties`, `PATCH/DELETE /v1/cases/{id}/parties/{party_id}`, `GET/POST /v1/cases/{id}/instructing-parties`, `PATCH/DELETE /v1/cases/{id}/instructing-parties/{ip_id}` (DELETE ends the row; history is kept), `GET/POST /v1/cases/{id}/instructions`, `GET/POST /v1/cases/{id}/links`, `DELETE /v1/cases/{id}/links/{link_id}`, `POST /v1/cases/{id}/conflicts/declare`, `POST /v1/cases/{id}/withdraw` 🔒, `POST /v1/cases/{id}/hold`, `POST /v1/cases/{id}/resume`, `PATCH /v1/cases/{id}/jurisdiction` 🔒, `POST /v1/cases/duplicate-check`; added in chunk A: `PUT /v1/cases/{id}/subject-key` (stores the keyed hash the duplicate check compares) and `GET /v1/cases/{id}/subject` (the subject's words for the current status).

- [x] New case asks "Who is this case for?" and sets `organisation_id` and `named_expert_id`
- [x] Any number of parties with pack role keys; a joint expert has two instructing parties and every draft is addressed to both (S4)
- [x] A supplementary letter creates an instruction version; a new question reopens a locked set with a warning; links and opinions stay (S7)
- [x] A conflict declared mid-case drafts a note; withdrawal sets status `withdrawn`, keeps served reports locked and cancels deadlines (S16)
- [x] Duplicate-case warning compares a keyed hash of the subject identifier; the identifier is never stored
- [x] Jurisdiction can change only before serving (409 after), with packs re-stamped and changes listed
- [x] On hold pauses reminders and queues jobs; resume restores them (foundation 0022: the worker leaves a held case's jobs `queued` with `case_on_hold` and messages about it are kept back; `POST /resume` calls `release_case_hold()`)
- Founder decision (parties after serving): a new party can be added after serving (201); editing or removing an existing party stays refused with 409 (database guard, AV409). The served report stays locked.
- [x] Subject status (living, deceased, minor) changes only vocabulary, proven under the fixture packs

## Chunk B notes (2026-10-17)
- T-02 (built in chunk C): `POST /v1/me/template/suggestions` suggests a report section per heading from the pack's report sections plus `other`; it runs on request, is never saved, and the expert saves the map with `PATCH /v1/me/template/mapping`.
- **Deadlines on withdraw:** `POST /withdraw` publishes `CaseWithdrawn`; slice G cancels the open deadlines and `deadlines_cancelled` is the real count.
- **Retention on withdraw (resolved on rebase):** withdraw does not set `delete_after`; slice H's 0802 starts retention for withdrawn cases.
- **Gap, i18n:** the keys the API returns (`setup.conflicts.warning.coverage_{none,partial}`, `setup.conflicts.question.<key>`, `setup.questions.warning.*`, `setup.today.{questions_to_confirm,profile_incomplete}[_action]`, note `label_key`s) go into `web/src/foundation/i18n/en-GB.json` with the screens (chunk C).
- **Gap, evals:** no `evals/.../expected/setup-*.json` rows yet; T-04 and the conflicts expectations are in the recorded fixtures and tests (`api/tests/fixtures/setup/record_setup.py`).
- Conflicts: the paragraph is the pack's `statement.none`, or `statement.disclosed` followed by the expert's details. Coverage counts roles whose `setting` is one of the specialty's `coverage_roles` (covered/partial/none/unknown); roles stay private to the expert.
- Today: "questions to confirm" per case for the named expert (screen 06); "profile incomplete" once, on the first case shown, while the name, profession, registration body or number, or a specialty is missing (screen 02).
- Report recipients: every current row of `instructing_party_contacts` (two or more are a joint instruction and all are recipients); a removed or replaced row is not one. An email address is validated on save; rows saved before 23 Dec 2026 are not cleaned.
- Profile: an empty save saves nothing. The registration number is checked against the jurisdiction pack's `registration_number_formats` (body name to regular expression) when the pack gives one; no pack does yet.

## Chunk C notes (2026-10-17)
- Screens built: S02 at `/profile`; S04 at `/cases/new` (new case) and `/cases/{id}/details` (letter upload and prefill, case details, who instructed you, same person check, oral instructions); S05 at `/cases/{id}/conflicts` (including declaring a change and stepping back with step-up); S06 at `/cases/{id}/questions`. Vitest under the launch and fixture packs; Playwright with axe, buttons at least 52px and text at least 17px in `web/e2e/setup/`.
- `GET /v1/me/template` gains `sections` (the pack report sections across the cell, plus `other`), because a heading is mapped outside any case.
- Prefill "Use this" only fills the form; the case changes when the expert saves. A second letter is sent as kind `supplementary`.
- Screen keys registered: `S02`, `profile`, `new_case`, `S04`, `case_details`, `S05`, `conflicts`, `S06`, `questions`. The header's Your profile link now shows (foundation reset the registry for the shell's own tests).
- **i18n (resolved on rebase):** no `setup.conflicts.question.<key>` keys; the note and screen show the pack's own question text (`NoteItem.label`).
- **Gap:** the drawn-signature path is tested only in the browser build (jsdom has no canvas); board fidelity was checked by eye against the PNGs.

## Review fixes (2026-10-17)
- T-04 stores a name in the letter's own words (the cited run), never the model's value, and refuses a name the identifier strip replaced; a key needs the pack's word (its label) in the cited words.
- Changing the packs (`PATCH /jurisdiction`) is not refused for keys held on other tables (party roles, current instructing party types, question kinds, conflict question keys): they are kept and listed as `held` for the expert to change, because every key is checked against the current packs and refusing would leave no way forward. Waiting key suggestions (party role, instructing party type, court track) are dismissed and listed as `dismissed`.
- `extract_questions` reads every letter version that has a file and no reading yet, oldest first, one step per version. Oral instructions never reopen the questions nor hide the lock (`questions_locked` skips kind `oral`). A letter added without its file reopens the set and warns `setup.questions.warning.letter_without_file`. A letter is read (OCR, then T-06; also `prefill_case`) only once `app.document_scans` records its file clean (audit 12, V2e): one with no verdict yet makes the job pause `service_busy` so the queue puts it back after a back-off and it carries on once the scan has answered (a final failure shows `read_failed` and `read-again`); a flagged one is never read, `reading` and `read_failed` stay false, the screen warns `setup.questions.warning.letter_blocked`, `confirm-all` answers 409 `letter_blocked`, and the letter pictures answer 423 `file_not_ready` / 409 `file_blocked`. A failed reading sets `read_failed`, warns `setup.questions.warning.read_failed`, `confirm-all` answers 409 `letter_not_read`, and `POST /questions/read-again` queues the reading again. With flag `focus_filter` on, a letter read for questions but with no finished `save_focus_issues_<n>` step in any job (its issues call failed outright, or the job paused on it) still awaits its issues: after a failed job `read_failed` is true and `read-again` queues a job that asks only T-06b for it (T-06 is not asked again, nothing is duplicated); a refused or invalid answer finishes the step as "no issues" and is not asked again. Flag off: unchanged.
- `case_links_add` also checks the linked case: the person can see it (`case.view_metadata`); since 0390 the same-organisation allowance of 0350 is gone.
- `app.expert_has_served` is revoked from public and granted to `app_api` and `app_worker` only (0360).
- Conflict answers keep an append-only `conflict_answer_history`, written only by a trigger (0370); saving the same answer again writes nothing. After a declaration, a changed answer sets `changed_since_declared` and warns `setup.conflicts.warning.declare_again` until the expert declares again (which drafts the note to every current instructing party); this holds after serving too, so no change is silent.
- The duplicate check takes an optional `case_id` that leaves that case out; S04 sends it on a check again, once this case's key is saved.
- Withdrawing from a served case keeps its served report locked (tested). Withdrawing cancels the case's open deadlines (slice G, through `CaseWithdrawn`) and reports how many.
- **Decision, T-02 runs on request** (finding 11): `POST /v1/me/template/suggestions` calls T-02 inside the request instead of as a 202 job, because it reads only the headings of one template (a few hundred words), is never saved and the expert waits for it on S02. See `docs/decisions/0014-t02-template-suggestions-on-request.md`; move it to a job if the eval shows calls over the request time budget.
- **Gap, plain text** (finding 13): `assumptions.text_verbatim`/`confirmed_text` and `case_instructing_parties.name`/`firm`/`email`/`reference` are stored as plain text (protected by RLS and storage encryption, not the per-case key), unlike party names, details and oral instructions. Encrypting them needs a migration and a change to every reader (slices D and E read assumptions); noted in the data dictionary.

## Rebase onto main (2026-10-17)
- The foundation migration for C's actions is now `0019_foundation_setup_contracts.sql` (was 0017, which main gave to slice H's close support); it keeps H's `case.settle`, `case.archive`, `case.reopen`, `case.view_audit` and `case.view_certificate` and `settled_at` in `cases_actor`.
- C's 14 tables are in `PURGE_ORDER` (`core/contracts/case_tables.py`) and `app.case_purge_order()` (0380); `case_parties_guard` lets the purge remove parties of a served case.
- Case routes are mounted by convention: a capability exports `<name>CaseRoutes`, mounted under `cases/:caseId` (`web/src/app/capabilityRoutes.ts`).
- Slice H reads instructing parties through `core/contracts/instructing_parties.py`: `instructing_party_contacts` (email, current or all) and `instructing_party_requests` (every set of instructions with the oral words).
- i18n: a unit test (`api/tests/unit/test_setup_i18n_keys.py`) fails when a `setup.*` key the API returns is missing from `en-GB.json`. Declared conflict questions carry the pack's own words in `NoteItem.label` instead of a `setup.conflicts.question.<key>` key, so no jurisdiction's wording is in en-GB.json (rule 11).
- Joint expert: every draft (each note topic, the declaration and the withdrawal) is tested to go to both current instructing parties and to no ended one.
- Withdraw and retention: slice H's 0802 records the withdrawal and starts retention for withdrawn cases (`close_cases_without_retention`), so C sets nothing. Deadlines on withdraw stay with slice G.
- Founder decision (case links): a link needs access to both cases. The linked case needs `case.view_metadata` for the person; otherwise it answers 404 and the database policy refuses the insert, so a link never reveals a case (0390 replaces the same-organisation allowance of 0350).

## Re-audit of 23 Dec 2026 (N-004, N-008, N-017, N-025, N-035)

- `DELETE /v1/cases/{id}/questions/{q_id}` (If-Match): only a question the expert added, before the questions were confirmed; soft removal (migration 0382). One with an opinion or range note answers 409 `question_has_writing` (0383); the expert-worded issue it gave is removed with it. A letter question that repeats a typed one carries `same_as`, and the screen offers to delete the typed one; nothing is merged without the expert.
- A kind's suggested "outside expertise" is the pack's mark until the expert answers Yes or No.
- A drafted note can be copied, opened in the expert's email, or closed.

## Rules that apply
1, 2, 4, 5, 6, 7, 9 from the root `AGENTS.md`.

## Out of scope
Uploading mechanics (foundation), bundle processing (A), report assembly using the template (F).

## Definition of done
Root checklist, plus: a test expert can complete the profile and reach confirmed questions on the fixture letter on staging.

## Design match (S02, S04, S05, S06)
- S04 (decisions 0043, 0046): `/cases/new` asks only for the files and a short name ("Prepare my bundle" needs records and a name). `/cases/{id}/details` is one form with one save: what the letter says (pre-filled and marked), who instructed you (with their email), the other side, who the case is about, what you were told. The same-person check and the letter upload are their own actions.
- S05 shows the pack's `coverage_question` (new field on `GET /conflicts`) with the answer taken from the server's coverage status; it is not stored separately. One "Confirm and continue" button saves, declares and moves on. The coverage row is not counted as a question; the balance is on the profile, not here.
- S06 has the letter pane, kind pill, and outside-expertise card; `QuestionOut` gains `answer_parts` and `outside_expertise_source` (the pack's parts, or "expert" when the expert flagged it).
- S02 has the progress ring, template style chips and a Done footer. A role is edited in place (`Role.version` / `Profile.version` are the If-Match value; 412 shows "changed somewhere else"). The declaration tile counts the wording's numbered points (`Wording.points`) and "Review wording" jumps to the wording.
- S04 drop zones show page counts from `GET /cases/{id}/files` (counted from the PDF page tree, no OCR, cached by sha256; null when unknown, then only the file count shows). Foundation could set `documents.pages` at upload instead.
- `questions.short_title` (migration 0395, 1 to 40 chars) comes from the T-06 `short_title` label or the question's first clause, and is on `QuestionOut` for S14 tabs. Foundation could expose it on `core/contracts/questions.py`.

- Data for boards (October 2026): `GET /me/template` and the upload answer gain `style_details` (read from the sealed file, not stored; S02 tiles show "Bold 14 pt"). `GET /cases/{id}/conflicts` gains `other_cases` (`checked`, `matches`, `organisations`): the named expert's other non-deleted cases compared by the patient identifier key, never named; S05 says how many were checked and that none matched. Party names are encrypted per case, so the check does not compare them (no spec yet). The jurisdiction vocabulary gains the required word `other_side_add_another` (S04 "Add another (e.g. a hospital trust)"); the patient options already follow the case-type pack order.

- **Decision, organisation's required template (O to C request, October 2026):** a case has no template field (`POST /v1/cases` is foundation's and the report builds into the template of the person the case is named to, or the organisation's required one in F), so a required template is chosen automatically and never refused: nothing in S04 can pick a different one. `GET /v1/new-case/template` says which applies; S04 shows `setup.new_case.template_locked` ("{name}'s report template is used for this case. You can't change it here.") when `locked`. Building with the required template is F's part (`app.case_report_template` is foundation's SQL and still reads the person's template).

## Audit 14 changes (AI security)

- A question or assumption starts where a sentence, numbered paragraph or item starts and stops where one ends (`Letter.whole_sentences`, by code from the letter's words): a cut-short run is widened to the whole sentence, never across a paragraph number; a run holding two paragraphs is refused; the paragraph number is not part of the stored words; two cuts of one sentence are one question.
- The tab label (`short_title`) is the model's only if it is a run of the question's own words side by side and in the question's order ("it was reasonable" cannot stand for "was it not reasonable"), with no hidden character and within the length limit (`own_label`; AUDIT-14 O-1); otherwise the first clause of the question.
- T-02 (`POST /me/template/suggestions`) has no case: it is held to 4 tries a minute per person and a per-person token allowance for the day (`person_token_limit`, `processing_paused`/`cost_guard` when used). Its schema bounds the heading index (`maximum`) and the number of headings sent.

## Focused review: issues in play (decision 0039; built, flags `focus_filter` and `focus_ai_terms`, both off by default)

Pull request 5 of the plan. Fills tables `focus_issues`, `focus_terms` and `focus_versions` (created by foundation, migrations 0077 to 0079).
- T-06b "issues in play" (`ai_tasks.py`, `prompts/t06b.md`, via `add-ai-task`): verbatim spans with word ids, checked by `letter.verify()` exactly as questions are, in the `extract_questions` job; recorded fixtures under `api/tests/fixtures/setup/recordings`; a letter issue is shown with its pack words, unticked, as soon as it is found; they are stored when the expert first ticks one, or confirms or edits the issue, not in the job.
- Words: pack topics matched by their `triggers`; T-06c (flag `focus_ai_terms`) for issues the pack does not cover: short terms only, input the issue wording only, identifier stripping first, expert ticks each word (failure mode F133).
- Endpoints: `GET /v1/cases/{id}/focus`; `POST /v1/cases/{id}/focus/issues`; `PATCH /v1/cases/{id}/focus/issues/{issue_id}`; `POST /v1/cases/{id}/focus/issues/{issue_id}/terms`; `PATCH /v1/cases/{id}/focus/terms/{term_id}`; `POST /v1/cases/{id}/focus/suggest-terms`; `POST /v1/cases/{id}/focus/confirm` (named expert only, action `question.confirm`; confirms any issue still waiting, ticks and adds no word (audit row FR-02), writes a version and queues `score_focus` through `queue_focus_scoring` in `core/contracts/focus.py`; 404 while `focus_filter` is off). `suggest-terms` answers at once (200), never as a job. Every suggested word, from the pack or the model, starts unticked and is used only once the expert ticks it; each word in the version says how it got there (`chosen`: `typed` or `ticked`). `chosen` is stored on the word when it is typed or ticked (`focus_terms.chosen`, migration 0385), so a suggested word the expert types counts as typed. Migration 0384 unticked the pack words an earlier confirm had ticked by itself (not those a spot check holds), marks them `focus_terms.unticked_for_you` and leaves one audit row for each case (`focus.words_unticked`, no person); `FocusOut.unticked_for_you` counts those still unticked, for the notice on the screen, until the next confirm there. A confirm says what the expert saw: `FocusOut.fingerprint` goes back as `seen`, and 409 `focus_changed` records nothing. Review fixes: the worker reads `focus_filter` for the case's named expert (foundation migration 0081); rewording an issue adds the new wording's pack words and retires the old wording's (`focus_terms.retired`, foundation migration 0082; rewording back offers them again, unticked); confirm on an edited issue is a no-op; suggest-terms refuses a removed issue; a version names a shared word under the topic of the issue's current wording; T-06c names no kind of record or word (the pack's `search_words` in `focus_topics.yaml` carries them); two confirms at once make one version (advisory lock, never a 500); every issue and word change is audited (`focus.issue_changed`, `focus.term_changed`, ids only). Second pass: a change to an issue or a word is only recorded; `GET /focus` says `pending_changes` (server comparison with the last version) and the issues screen is done only when it is false; only `focus/confirm` makes a version and queues scoring (again when the last scoring failed or never started); typing a word the model suggested ticks it; issue numbers are taken under a per-case advisory lock; the issues step (T-06b) of `extract_questions` runs after the questions are saved, a refusal means no issues and a pause never repeats T-06. `make api-client` after. Third pass: each word's `origin` is in the confirmed snapshot (a snapshot without origins is not a change); `focus_settings` (migration 0391, own table with RLS and in the purge order) holds the optional date of the event the case is about, `PUT /v1/cases/{id}/focus/index-date` (`question.confirm`, flag-gated, 422 for a future or malformed date) and `FocusOut.index_date`; confirm writes `index_date` into the snapshot (left out when none). Foundation owes `focus_settings` in `case_tables.py` (CASE_TABLES and PURGE_ORDER) and a seeded row in `tests/support/case_rows.py`.
- The period the expert reads in full (decision 0048, items 1.5 and 1.8; built): `PUT /v1/cases/{id}/focus/period` (`{start, end}`; `question.confirm`, flag-gated, 422 `invalid`, audited `focus.period_changed`) and `FocusOut.period`; confirm merges `frozen_settings` into the snapshot, and a difference in pack versions alone is not a pending change. `PUT /focus/index-date` stays for old cases until the screens move. A new confirm needs a period: 422 `invalid`, checked after 409 `no_issues`; the date of the event does not stand in for it, and only a version confirmed before the period existed is still read through its date.
- The words a spot check collected (decision 0048): `add_focus_words(conn, case_id, person_id, terms)` in `routes_focus.py`, which `app/main.py` registers as the reader's `reader.add_focus_word` (setup may not import the reader). The words name no issue, so each goes on every issue not removed, ticked, as the expert's own (a word already there is not added twice, an unticked one is ticked again); then it confirms once, so there is one version and one sort, and any other change waiting is confirmed with it. No period or no issue refuses it as a confirm does and the words go on waiting.
- The expert's choice (decision 0039, amended; built on `feat/focus-user-choice`): the setup routes now gate on `require_focus_on` (the flag AND the choice) and the job on `on_for_case`; `focus_ai_terms` stays a plain flag. `PUT /v1/cases/{id}/focus-choice` (`{enabled}`; `question.confirm`, named expert only, 404 while the flag is off, no step-up, audited `focus.choice_changed`) records it through `set_case_choice`. The trap: with the choice off the issues step of `extract_questions` is not run and so not recorded in `job_steps`, so the letter stays in `letters_awaiting_issues`; switching on queues one `extract_questions` job (reusing a queued one, under an advisory lock) when `app.setup_issues_awaited` (migration 0392) says a letter waits, and that job asks only for the issues (the questions are not asked again). While such a job is queued, running or paused `GET /focus` says `reading`, so the screen learns over the existing `useOnCaseChange`, never by polling. Switching off deletes nothing; switching on again shows the same issues, words and version.
- Scores on switching on (decision 0039, amended): a real change of the case's choice from off to on (`PUT /focus-choice`; the previous resolved state is read under a per-case advisory lock `focus_choice:{case}` held to the end of the request, so two simultaneous PUTs cannot both see off) with a confirmed focus version queues a full rescore through `queue_focus_scoring` (the foundation queue the confirm route uses; slice A's tables are not touched), whatever `scoring_status` says: records added while it was off were never scored though the status can still read `ready`, and scores are rewritten when an entry is scored again. Nothing is queued for on to on (a repeat PUT or double tap), on to off, no confirmed version, or while a `score_focus` job is already queued, running or paused (read from `app.jobs`). The job row's change reaches the open screen over `case_jobs` (`useOnCaseChange`), never by polling.
- The issues step's name (migration 0394): the issues pass records `save_focus_issues_<n>` only when it runs. It used to record `save_issues_<n>` even with the flag off and no call made, so every older letter carries that step with no issues; `app.setup_issues_awaited` and `letters_awaiting_issues` read the new name, so those letters count as awaiting and switching on (or `read-again`) asks T-06b once. A letter whose pass genuinely ran under the old name is asked once more, which is safe: duplicates are refused and removed issues stay removed. No `job_steps` row is deleted or rewritten.
- An issue from each confirmed question (decision 0039, amended): while focused review is on for the case, a question the expert confirms or rewords also becomes an issue (`focus.seed_issues_from_questions`, called from `PATCH /questions/{id}`, `confirm-all`, `PUT /focus-choice` on switching on, and at the end of the issues step of the job). No model call: a question in the letter's own words gives a `suggested` issue of origin `letter` with the question's text and word ids; one reworded or added by hand has no letter span, so it gives an issue of origin `expert` (the foundation table starts these `confirmed`, so they cannot be `suggested`) with the pack's words added as for any issue the expert types. Duplicates (`focus.stands_for`, the same in both orders): a candidate is a duplicate only when its text equals an existing issue's after squashing spaces and case, or every one of its letter word ids is among ONE existing issue's (it adds nothing); one that only shares some words, spans two issues or questions, or reaches beyond an existing issue is kept as its own suggested issue and the expert decides; removed issues count only on the same terms (a removed issue suppresses the same words or a span inside it, not an overlapping wider one); the question remembers the issue it gave or was tied to in `questions.seeded_issue_id` (migration 0393), so switching off and on, a reopened set or a second edit never makes a second one; the letter pass (`_save_issues`) skips a candidate a seeded question already stands for on the same terms. Nothing is deleted when a question changes later.
- Web (the switch, `FocusSwitch.tsx`, foundation words `focus.choice.label` and `focus.choice.help`): under the title of `Questions.tsx`, shown only while the server says the flag is on (`available`), also after the questions are confirmed so it can be changed later; the footer's next step is Issues only while `on`. `Issues.tsx` with the choice off shows a short notice and a link back to the switch, asking for nothing.
- Web (mock-up `S06b-IssuesInCase`): an "Issues in this case" step in the `Questions.tsx` flow: the issues in the letter's words, ticked related words, add your own; one main action, "Confirm issues"; one optional date field, "Date of the event the case is about", with a help line. "Confirm issues" is the only button that saves: it sends the dates typed, then confirms, and the footer says "Saved." once it is done. A tick shows at once and is sent straight away (`useTicks.ts`); Confirm waits for any still on its way, and a tick that fails shows what the server holds. Confirm stops at words typed and not saved, and reads the latest first: if it is not what was on the screen, it shows it, says so and confirms nothing.
- Web (the dates to read in full, decision 0048, item 1.8): a card "Must read in full" (the glossary's name for the group) above the issues, with a first day and a last day, how long that is in plain words, and a plain list of what must be read in full. "Confirm issues" saves them. Confirming without them (422 `invalid`) shows why inside the card and moves to the empty day; days in the wrong order and a last day still to come have a message each and move to the last day. A case with a confirmed version but no dates is not called done, whatever `pending_changes` says: it is asked for the dates (with a line of its own when it has the date of the event). The date of the event stays on the screen: the sort still uses it. `GET /focus` carries no `source`, so the screen never shows the days worked out from that date. Sorting again: there is no endpoint of its own; `focus/confirm` with nothing changed queues the sort again only when the whole sort failed or never started, not when one search failed.

- Reading a letter takes its own case lock (`letter`, migration 0381), so questions appear while the bundle is prepared. Confirming the set queues `suggest_links` (slice D). The profile holds the hourly rate and currency that invoices start from (U-077).
