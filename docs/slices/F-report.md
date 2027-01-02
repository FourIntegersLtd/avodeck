# Slice F: Report and sign

Owner: Claude session, branch `slice/f-report` · Phase: MVP · Migrations 0600–0699

## Goal
Avodeck assembles the expert's report in their own Word template, with the court's required contents, a methodology appendix, and every citation linked to a checked fact on a page they read. A final check runs 28 checks. The expert then signs with the declaration from the pack, the version is locked and fingerprinted, and they mark it served. Time is tracked quietly so they can send an invoice.

## Screens
- 16 Your report (`S16-Report`): sections, compliance checklist, page count, citation style
- 17 Final check (`S17-FinalCheck`; the board's score ring is not built, FR-25: the title counts in words): results with "Fix it" links; optional colleague spot-check
- 18 Sign and send (`S18-SignSend`): signature, declaration, lock, download, mark served
- 18b Time and invoice (`S18b-Invoice`)
- Today cards: registers "report ready to check", "final check failed" and "invoice not sent"

## Endpoints (architecture 5.2)
- `POST /v1/cases/{id}/report/build` → 202; `GET /v1/cases/{id}/report`; `GET /v1/cases/{id}/report/preview/{page}`; `GET /v1/cases/{id}/report/paragraphs?section=` (text of the built paragraphs, read-only; the report's `sections[].done/total` count answered questions on the opinion section; each version carries `title` (the case type pack's `report_name`, a colon and the case label, else the version name) and the report carries `court_track_label` from the jurisdiction vocabulary `court_tracks`); `PATCH /v1/cases/{id}/report/settings`; `GET /v1/cases/{id}/report/methodology`
- `POST /v1/cases/{id}/report/word-import` (Phase 2; returns 501 in MVP)
- `POST /v1/cases/{id}/report/final-check` → 202; `GET /v1/cases/{id}/report/final-check/latest` (a result may add `checked`, `total`, `unit` for passed checks and `explain`, the pack's line for a failed pack check)
- `POST /v1/cases/{id}/spot-checks`; `GET/POST /v1/spot-checks/{token}[/responses]` (no login; expiring token plus emailed code)
- `POST /v1/cases/{id}/report/sign` 🔒; `GET /v1/cases/{id}/report/versions/{v}/download?format=docx|pdf`; `POST /v1/cases/{id}/report/versions/{v}/serve` 🔒
- `POST /v1/cases/{id}/time/heartbeat`; `GET /v1/cases/{id}/time`; `PATCH /v1/cases/{id}/time/adjust`; `POST /v1/cases/{id}/time/estimates`
- `POST /v1/cases/{id}/invoices`; `POST /v1/cases/{id}/invoices/{inv_id}/send`

## Tables owned
`report_paragraphs`, `citations`, `final_check_runs`, `spot_checks`, `spot_check_address_tries`, `time_entries`, `invoices` (rate, total, currency from the expert profile). Writes the `report_versions` contract table (foundation owns locking at database level). Adds `paragraph_id` rows to E's `lint_issues` for whole-report lint.

## Worker jobs
- **`build_report`:**
  1. Load the expert's template and heading map (C).
  2. Take sections from the case-type pack's `report_sections.yaml` and required contents from the jurisdiction pack's `report.yaml`.
  3. Fill content controls with python-docx / docxtpl: opinions with citations (E), chronology from verified facts, documents list, conflicts declaration (C), and the methodology appendix (built from `ai_calls` metadata, `page_reads` counts and `fact_verifications` counts; model IDs, regions, prompt versions and dates, never content).
  4. Render the PDF with LibreOffice headless in the worker image.
  5. Store both files and create a `report_versions` row of type `draft`.
- **`final_check`:** 26 code checks plus T-17. The list is the core checks plus `final_checks.yaml` from the case-type and jurisdiction packs.

## Final checks (code unless marked)
Core checks include:
- every question answered or deferral explained;
- every citation resolves to a verified fact on a read page;
- every quote matches verbatim;
- all pages read;
- no unresolved findings (D) left undecided;
- points against considered for each breach question (pack);
- guidance cited was in force on the date of care;
- the subject's age agrees with date of birth and event dates;
- conflicts declared;
- expert details complete;
- page limit for the track (pack);
- the statement of truth is present with the exact pack wording (pack);
- required contents are present (pack);
- dismissed lint issues all have reasons.

**T-17** runs T-15a over the whole report (tone and expertise). It produces warnings, never edits. If it cannot run (invalid answer twice, cost budget paused, no model) the run stores `warnings_status = not_run` and S17 says so; it never reads as "no warnings". Asking for a final check while one is queued returns that job (AUDIT-14 F95 to F97).

## AI tasks (architecture 6.3)
| Task | Model | Input | Output | Check |
|---|---|---|---|---|
| T-02 heading map | (C's) | — | — | Read only |
| T-17 Tone and expertise | Sonnet 5 | Whole report paragraphs | Same schema as T-15a | Warnings only; the expert dismisses with a reason or fixes it in screen 15 |

## Contracts
- **In:** opinions and citations (E), template, profile, signature, declaration and conflicts (C), `citable_facts()` and page-read log (B), findings (D), questions (C), pack sections, checks and declarations (foundation).
  Each need maps to a `core/contracts` function (run on the caller's connection, API or the case's job):
  - Template and heading map (C): `profile.report_template(conn, case_id)`: the named expert's latest template (`storage_path`, `sha256`, `heading_map`, `style_map`, `mapping`). Needs `report.build` or the case's job.
  - Declarations (C): `profile.declarations(conn, case_id)`: the named expert's wording (`kind`, `text`, `locked_at`) for the case's jurisdiction; the fixed wording comes from the jurisdiction pack.
  - Signature (C): `profile.signature(conn, case_id)`: the newest signature (`storage_path`, `sha256`, `method`, `width`, `height`). Needs `report.sign` or the case's job.
  - Conflicts declaration (C): `profile.conflict_declaration(conn, case_id)`: latest `outcome`, `declared_at`, `out_of_date` and the answers (detail sealed under the case key).
  - Methodology appendix: `ai_calls.ai_call_summary(conn, case_id)`: per task, model ID, region and prompt version, the number of calls and first and last time; no content.
  - Verified facts and the read log (B): `facts.citable_facts()`, `reading.page_read_log` and `reading.verification_counts`; questions (C): `questions.confirmed_questions`; case people: `members.case_member_names`.
  - Opinions (E): `opinions.latest_opinions(conn, case_id, crypto)` (never `app.opinions` directly).
  - Citations (E): `citations.citation_problems(conn, case_id, reads)` in the final checks; signing is blocked while it returns any problem.
- **Out:**
  - A **locked served `report_versions` row** with SHA-256 of the DOCX and PDF. G, I and H depend on it.
  - The `report_served` event in `core/contracts/events.py`: `{case_id, version_id, served_on}`. G subscribes to create deadlines; in the MVP nothing subscribes.
  - Invoices (H exports them).
  - Time totals.

## Acceptance tests (write first)
- [ ] Building with the fixture template keeps the expert's styles (paragraph and heading style names unchanged), and section order follows the confirmed heading map.
- [ ] Every citation in the DOCX renders as page (or paragraph, per settings) and maps to a `citations` row whose fact is in `citable_facts()`.
- [ ] Changing citation style triggers a rebuild and creates a new draft version. Older drafts are kept.
- [ ] The methodology appendix lists each AI task used with model ID, region, prompt version and date, plus pages read / total. It contains no prompt or response text.
- [ ] Final check on the synthetic case, with one planted uncited date, one unread page and one undecided finding, fails exactly those three checks. Each has a "Fix it" target (screen and item).
- [ ] The statement of truth check fails if the text differs from `declarations.md` by one word. The expert cannot edit the wording.
- [ ] `sign` returns 403 `step_up_required` without recent MFA, and 409 if the latest final check did not pass or is older than the latest draft.
- [x] `sign` refuses (`final_check_needed`) a draft whose title page, conflicts statement or added declarations or confirmed questions no longer match; `recipient_email_invalid` refuses every email serving (not signing: the report may not go by email) while there is no instructing party or the newest one has no real address. A required-content item's section is its pack `section`; an item with none stays a tick the expert makes; a section of one word is not content.
- [x] Screens (23 Dec 2026 re-audit): the court-part ticks save one at a time; "Check my report" runs the check, as does an out-of-date result; failed and unchecked cards say so; downloads save the file and say so; a case with no records says to add them; currencies are short with the rest behind "Another currency"; paragraph numbers restart in each section; a section shows the pack's `hint` when given.
- [x] `sign` also refuses (`final_check_needed`) after a change of the expert's printed name, the court or claim number, or any opinion or section text saved since the draft was built; the latest final check then reads as not current. The title page prints the court or claim number; the declarations carry the conflicts section under the pack's `conflicts_wording`.
- [x] `sign` asks again whether every thing to look at is decided (once at the start, once just before the seal): one made after the final check passed gives 409 `final_check_needed`, and `/final-check/latest` stops saying `current` and `ready`, for everyone who may see the case. A run whose reading checks have new "Fix it" pages, with the same counts, is also not current.
- [x] The report calls pages and entries "marked as read" where the count includes pages read from an entry (the methodology note and its line on S16, the line on entries to read in full, entries not sorted); only the appendix's first line says "read in full", and it leaves those pages out.
- [x] `age_consistent` (A-14): an age a verified fact states agrees with the date of birth on that fact's date, one year either way (age words by language in `report/words.py`); a disagreement is a warning, never a block (the words may give a relative's age); no date of birth, or an undated fact stating an age, is `not_run` with its own code.
- [ ] Open: required-content items the pack names no section for are still ticked by hand.
- [ ] Signing sets `locked_at`, stores SHA-256 of both files and writes to the audit log.
- [ ] Any later change to that row returns 409 (API) and fails at database level (core test).
- [ ] `serve` (🔒) records `served_on` and `sent_via`, sets case status `served`, and emits `report_served`.
- [ ] Downloads stream with `no-store` and are audited.
- [ ] Spot-check: 10 random cited facts. The colleague sees watermarked page crops only (no full pages, no patient name), the link expires, a code is emailed, and responses are stored.
- [ ] Heartbeat counts only when the tab is visible and there was input in the last 2–5 minutes. Stage comes from the current screen. Adjustments are audited.
- [ ] The invoice PDF uses the expert's rate and currency. It is emailed via Resend with no clinical content (only the case reference and amount).
- [ ] T-17 output schema has no free-prose field. T-17 never changes paragraph text.
- [ ] No slice code contains rule names or declaration wording (core scan); with the fixture jurisdiction the checklist, declarations and page limits change accordingly.
- [ ] Screens 16, 17, 18 and 18b pass Playwright + axe and match their canvas boards.

## Behaviour rules this slice must build (architecture 10, 5.4)

These came out of the behaviour audit and are in scope. Each bullet is an acceptance test to write first. Permissions come from `docs/spec/permissions.md`; scenarios from `docs/spec/scenarios.md`.

**Extra tables owned:** `report_snapshots`, `report_servings`, `credit_notes`, `invoice_payments` (insert-only, no case_id: purged with its invoice), `report_settings`, `report_section_texts`, `report_section_versions` (every saved body of a section, trigger-filled, append-only, no case_id), `report_builds`; personal `billing_profiles` (team ones in O). Colleague spot-check routes: `GET /v1/spot-checks/{token}` and `POST /v1/spot-checks/{token}/responses`.

**Extra endpoints:** `GET /v1/cases/{id}/report/versions/{v}/snapshots`, `GET/POST /v1/cases/{id}/report/versions/{v}/servings` 🔒, `POST /v1/cases/{id}/report/versions/{v}/withdraw` 🔒, `PATCH /v1/cases/{id}/invoices/{invoice_id}/payment`, `POST /v1/cases/{id}/invoices/{invoice_id}/credit-notes` 🔒, `PUT /v1/me/billing-profile/bank-details` 🔒, `GET/PUT /v1/organisations/{org_id}/billing-profile/bank-details` 🔒 (PUT).

- [x] Signing freezes CV, declarations, signature, template, pack, guideline-table and instruction versions and conflict answers; a later profile change doesn't alter the signed report
- [x] Served documents are named from the pack ("Report 1", "Supplementary report 1"…); drafts numbered per case
- [x] One serving row per recipient; deadlines use each service date (S4)
- [x] A served report can be withdrawn with a reason, stays locked and readable, and nothing builds on it
- [x] A citation whose fact changed or was rejected fails the final check until reviewed (S8)
- [x] A mandatory pack correction blocks signing until acknowledged (F34)
- [x] Invoices come from the case organisation's billing profile with gap-free numbering per issuer; sent invoices never change; corrections are credit notes

## Build notes (2026-10-18, decisions taken while the founder was away)

Decisions (defaults; change by decision record if wrong):
- Signing runs in the request (no job); snapshots are taken at signing. PDFs are drawn with reportlab (LibreOffice PDF is a later request).
- Invoice issuer: the organisation's billing profile for a team case, the named expert's own for a personal case (`app.case_billing_profile`). The rate falls back to the expert profile's hourly rate when the currency matches.
- An invoice PDF is stored (sealed) only when sent, with its number; a draft PDF is drawn on request and never stored. The reference is the instructing party's reference, else the case id. The invoice mail carries the case id, number and amount only (no names); the PDF is not attached (the expert downloads it).
- Time: only the named expert's time is billed; heartbeats count when the tab is visible and input was within 5 minutes; a break over 5 minutes starts a new entry.
- Spot-check: up to 10 random cited facts from the latest report that cites anything; token and code kept as hashes; 7-day expiry; five wrong codes lock the link; crops around the cited words only (never the page), party names and pack identifiers blacked out, watermarked, sealed with a key derived from the link token; every opening or refusal is audited without a person; answers are kept once.
- Web: S18 has no signature canvas (`SignIn` takes the confirm tick; the saved signature comes from slice C). Snapshots view and "add another recipient" form not built yet.

Invoice details (founder approved 2026-10-18; migration 0606, table `time_estimates`):
- Invoice statements come from the jurisdiction pack's optional `invoice.yaml` (`MergedPack.invoice_statements()`; gb-eaw: fees not dependent on the outcome; the fixture pack has none). They are frozen into `invoices.statements` when drafted and print below the total; a pack without any prints nothing.
- Bank details (account name, sort code, account number, IBAN, SWIFT/BIC) are optional, loosely checked columns on `billing_profiles`. They are plain columns, not sealed: billing profiles are not case data and do not use `CaseCrypto`. The expert changes their own (`PUT /me/billing-profile/bank-details`), an organisation owner or admin the organisation's (`/organisations/{org_id}/billing-profile/bank-details`, anyone else 404); every change needs step-up and writes `billing_profile.bank_details_changed` with no values. The draft's issuer snapshot carries them; the PDF's "How to pay" box shows only when filled in. They are never put in any email (`invoice.sent` carries case id, number and amount only).
- Time estimate: append-only `time_estimates` rows per pack workflow step (hours, optional fixed fee), `POST /cases/{id}/time/estimates` (`invoice.create`, audited `time.estimated`); the newest row per step counts. One figure for the whole case (stage `whole_case`) is the usual way and replaces any earlier split; steps given after it replace it (U-077). Billing details are per person, start from the profile, and the currency starts as the pack's. S17 is one screen with sign and send ("Check my report" builds a new draft first only when the report would now print something else, `POST /report/final-check?build=true`; `report_builds.printed_sha` is the hash of everything printed that decides it, `new_draft_no` on the result names the draft a check made, until a finished check has told of it, and S17 says so (ROUGH-016); the hash covers the code of `docx_out.py` and `pdf_out.py`, and so does the marker signing compares (FR-08 below); `POST /report/build` always builds); S16 is typed into the paper. `GET /cases/{id}/time` gives each step's estimate beside its time and `over_estimate` (percent and the pack's instructing-party word) when the time on the estimated steps is over their estimate by more than the pack's `estimate_overrun_percent` (gb-eaw 20, fixture 50; no notice without it). The notice never blocks. The draft freezes `estimate_amount` (fixed fee, else hours at the invoice rate) and the PDF says "Estimate given: X. This invoice: Y." in the invoice's currency, Y being the invoice total including tax.
- The purge order for `time_estimates` was added to 0699 (it runs after 0606 and is F's last definition of `app.case_purge_order()`).

Foundation requests:
- Done: mail templates `invoice.sent` and `spot_check.code` in `app.core.email` (F's own outbox is gone; the invoice email carries no attachment).
- Done: the colleague's routes `GET /v1/spot-checks/{token}` (code in the `X-Spot-Check-Code` header) and `POST /v1/spot-checks/{token}/responses` on the public router (`routes_colleague.py`, mounted in `main.py`). Every outcome is 200 with a `status` (`ok`, `bad_code`, `locked`, `expired`, `unknown`); a wrong code commits so the five-tries lock trips.
- Done: `core/contracts/invoices.case_invoice_rows` (slice H writes `invoices.csv` from it) and `core/contracts/profile.named_expert`.
- Done: section and appendix labels in the pack (`report_sections.yaml` entries are `{key, label}`; `MergedPack.report_appendices()`; the case pack serves `report_appendices`); screens 16 and 17 show them.
- Done: the case frame mounts `useTimeHeartbeat` (`foundation/lib/timeHeartbeat.ts`) for every screen a pack step holds; F's routes name pack screen keys (`report`, `final_check`, `sign_send`, `invoice`).
- Done (0608): a team case builds in the organisation's `policy.required_template_id` template when set (`app.case_report_template`), else the named expert's own; test `test_a_team_case_builds_in_the_organisations_required_template`. Agency and personal invoice numbers run apart without gaps (`test_agency_and_personal_invoice_numbers_run_separately_without_gaps`).
- Still open: page-limit accessors and T-17 prompt context in packs; a CV snapshot source; email attachments; a per-address rate limit on the public spot-check routes (core has no limiter).

## Audit 16 additions (document provenance and output integrity)

- PV-14: a citation to a page set aside (confirmed copy, quarantined, replaced) or unreadable with no typing renders `[?]`, is not recorded, and fails `citations_resolve` (or `facts_unchanged_since_cited` for a changed section fact) naming the page (S08 or S10); the expert's own sections are checked like opinions, and `sign` re-checks both (409 `citation_problems`). Code: `provenance.py`, `checks.py`, `assemble.py`.
- PV-15: `all_pages_read` also fails for unreadable pages with no typing, a failed page reading, and a processing job still going (the newest of each kind queued, running, or paused with a code the worker resumes itself; a job that failed for good or is paused for a person is not "open", and the page checks above still catch what it left unread); set-aside pages are not counted as unread. The methodology appendix (and `GET .../report/methodology`: `pages_set_aside`, `incomplete`) lists what was set aside and incomplete; builds are never blocked; a page shortfall is advisory. The chronology lists undated entries and labels an expert-entered date.
- PV-12: `report_section_versions` (migration 0610) and the audit action `report.section_saved`.
- PV-18: `report_builds.job_id` already joins the build to `jobs.code_version` (control test only).
- FR-08, FR-09: `report_builds.builder_version` (migration 0618) is a marker of the words tables, the pack's headings, declaration, figure and view wording, its date order, `BUILD_FORMAT` in `assemble.py` (raise it when code changes what is printed and no wording does), and the code of `docx_out.py` and `pdf_out.py` (`checks.draft_marker`). A draft with another marker, or none, is out of date (`older_wording`): signing answers 409 `final_check_needed` until it is built again. A stored check run is out of date when today's checks, or the pack's words for them, are not the ones it ran with, or when the pack's required contents or page limits have changed since (`final_check_runs.rules_sha`, migration 0619; `checks_moved_on`). `tests/repository/test_report_build_format.py` holds what a draft prints and fails with what to do when it changes. Locked versions are never compared or changed.
- The methodology note says the software checked the wording of the report (T-17) when one final check read every paragraph of the expert's own that this draft prints (`assemble.own_words`; a run of a draft with none read nothing), or is to: a model in the cell and the case's last run not `not_run`. A report cannot be signed without that check, so the check itself makes no new draft, and once paragraphs have been read a later failure changes nothing. If the checks did otherwise than a draft says, `final_check` builds it again to say what happened and checks that one (warnings keep their places), so a run that passed can be signed and T-17 still blocks nothing. The report never says less than the methodology panel (one rule, `method_help.says_less`): unless it prints `help_wording`, which covers both, it prints `help_wording_opinion` where the opinion screen's check (T-15a) is listed and `help_wording_earlier` where T-17 is listed, both where both are. Those two say only that words were sent to be checked, so they stay true of an answer nobody could use. The final check builds a draft again that says less; signing answers 409 `final_check_needed` for one, asked again beside the seal; and the last check reads as not current, so the screen offers the check before signing. A call to a model reading the words is stored only when it answers, so the opinion check (slice E) and the final check's T-17 hold the case's wording lock shared until then (`core/contracts/wording_lock`), and signing takes it alone without waiting: 409 `final_check_needed`, nothing written.
- QA WRONG-012: the methodology panel reads the case's AI calls through `app.report_ai_call_summary(case)` (migration 0620, security definer, metadata only, API role only), which checks `case.view_content` once; the build's own job reads the table, whose worker policy is quick. Row-level security on `ai_calls` checks it for every row, and on a 900-page case that ran past the API's 5 second limit on one statement. A test holds the panel to a fixed number of queries, none of which makes an access check for each row (`test_report_methodology_speed.py`; the case is `tests/support/report_big_case.py`).
- Rule 8: once the main report is served (or withdrawn after serving) no draft is left to check or sign: `latest_draft` returns none, so both routes answer 409 `not_built`, and signing holds the case's version rows so that a serve under way is seen first. Of several signed main versions only one can be served: another is refused with 409 `served_use_supplementary` until the served one is withdrawn. Supplementary reports are not affected.
- Locked version rows (`report_paragraphs`, `citations`, `report_snapshots`, `report_builds`) refuse change and deletion (AVLCK) outside the case purge.
- QA ROUGH-019: `GET .../report/final-check/latest` takes a fixed number of statements however many pages or tone warnings there are (`test_report_final_check_speed.py`). It answers through `ReadOnce` (`read_once.py`), which asks the database each question once for that one read-only answer (signing does not use it: it reads again after its locks); the flagged sentences are read in one statement; and whether an old answer still stands is worked out from `Reading`, the part of the final check's inputs the reading checks may use, so neither the facts nor the report's words are opened (signing re-runs the same checks from it). The pages the expert opened come from `app.report_opened_page_ids(case, person)` (migration 0621, security definer, API role only, the person's own rows), which checks access once; row-level security on `page_pictures_served` checks it for every page. The build and the check jobs read the table. What makes an answer out of date did not change: `test_report_final_check_stale.py` has a row for each reason, with what signing says.

## Rules that apply
1, 2, 4, 6, 7, 8, 9, 10, 11 from the root `AGENTS.md`.

## Out of scope
Writing opinions (E), supplementary reports after serving (G, though it reuses `build_report` with `type = supplementary`), Word round-trip import (Phase 2), e-signature for joint statements (I).

## Definition of done
Root checklist, plus: on staging the synthetic case builds, passes the final check once the planted problems are fixed, signs, locks and is marked served, and the hashes verify on download.

## Review scope, AI statement and final checks (decision 0039; built, on for a case only while the flag `focus_filter` is on and the expert's choice for the case is on)

Pull request 7 of the plan. No new table (this slice's range is full); everything is built from the read log and the focus version.
- A generated appendix in `report/assemble.py` (mock-up `S16b-WhatIReviewed`): records read in full (from `page_reads`), records not opened, the issues and words used (the focus version), the spot-check result, and an AI-use statement (fixed wording: what Avodeck did, and where the words came from: origin `pack`, "Some of the words above came from a list kept in Avodeck."; origin `ai`, "Some of the words above were suggested by Avodeck."; nothing for the expert's own words or an older version with no origin. An origin does not record that the expert ticked a word, so the appendix never says so). The appendix says "the searches did not pick up" an entry, never that it did not match the issues. Until a report is built with it, S16 shows the section as to do. `GET /report/final-check/latest` answers `current: false` when the reading checks that apply have changed since the run (issues confirmed, focused review switched), or when their results have for the named expert (a page read), so S17 runs the check again (FR-04). Signing re-runs the reading checks and answers 409 `final_check_needed` if the appendix is no longer true (F136). Wording comes from the report's own words (`report/words.py`, i18n keys; a deliberate choice, not the jurisdiction pack, because the statements describe what the expert did and name no rule or party); the appendix is generated and sits outside the pack's section list.
- Final checks (`report/checks.py`, pack `final_checks.yaml`): with focused review on for the case (flag `focus_filter` on for the named expert AND the expert's choice on, via `core/contracts/focus.on_for_case`) and a confirmed focus version, `all_pages_read` is replaced, in its place, by `review_scope_stated` (the built appendix `review_scope` agrees with the read log, the focus and the spot check as they are now) and `spot_check_done` (a draw row exists for the current version and every drawn entry is answered; a draw of no entries, from an empty not-matched pile, is done, F134; no row yet is not done, F132). `spot_check_outcome` reads the real `focus_spot_checks` row; migration 0611 gives the worker select on it for the job's case. `review_scope_stated` keeps the page gate's other two guards (PV-15): a page that cannot be read and has no typing (fix S10) and records still processing (fix S07) block signing. The appendix lists the pages the computer could not read (nobody has typed them in and the expert has not read them) apart from pages not opened, and says "the whole pile" when the draw was the whole not-matched pile. Focused review is worked out for the CASE, not the person asking: the flag for the named expert (`app.case_expert_flag`, migrations 0612 and 0613: the job branch is for the worker role only) and the choice saved on the case (never the account default; decision 0039 amendment of 2026-12-25), in the routes and in the worker alike, so a viewer sees the section the expert's report has. The appendix tells pages read in full from pages read through an entry (`page_reads.via = 'entry'`, `core/contracts/reading.entry_read_page_ids`), pages opened but not read and pages not opened (`served_page_ids` on `page_pictures_served`, which 0612 lets the worker read for its own case). When the flag or the choice is turned off, or the focus goes, after a build stored the appendix (and the report is not yet served; a served report always shows the appendix it was sealed with, rule 8), `GET /report` and `/report/paragraphs` show no `review_scope`, `all_pages_read` is back, and it also asks for a new build (S16, build) because the sealed files still carry the old appendix. A served or signed report is never touched by a later change of the choice: the screens read the appendix stored with the sealed version and nothing re-reads the choice after signing (rule 8). A case with the choice off, or without a focus version, keeps `all_pages_read` and its audit 16 PV-15 rules unchanged.
- The report never says every page was read unless every page was.
- Decision 0048 (built, no new table): the final check `obligations_read`, in every case, names each page the named expert still has to read (`core/contracts/review_obligations.py`; at most 50 links, true count; with focused review on, `still_checking` or `checking_stopped` while the case is not reconciled, which blocks signing too; with it off no reconciled ledger is asked for, because `all_pages_read` asks for every page). For a focused review it also asks for the page of every entry the sort never reached, and answers `sorting` while a sort runs and `sort_again_needed` after a failed one, or for a version with no period set by the expert. It is run again at signing; `spot_check_done` asks for a hundred entries or the whole pile in sight, the entries to read in full left out, and does not accept a finished check of the old five, or one with words still waiting to be applied (`words_waiting`); the appendix states the facts of the sort (`report/scope_facts.py`): the dates to read in full and why each entry was on that list, entries opened by type and year, each search (one with nothing to look for is not called switched off), what the software could not read reliably (`report/scope_unread.py`: pages with no facts listed and entries in the group "Could not be read reliably", the same figures as the bundle screen and the reading order, `test_report_unreadable_counts.py`), entries never sorted, pages whose entries could not be listed, earlier spot checks, what a sample does not show, and that a computer set the order. Counts and dates only. A failed search is stated and does not block signing. Tests: `test_report_focus_core.py`, `test_report_focus_appendix.py`. The appendix also says that the AI model only suggested the reading order (when that search ran, wholly or in part), and how many drawn entries are no longer in the records; neither blocks signing. When pages are set aside, the numbers of each search are given as at the last sort (setting a page aside queues none), and what it could not look at can include entries on those pages (which ones is not recorded). Pages only suggested as copies are not set aside: their entries stay in the totals and on the list to read in full, and the appendix and the methodology note state their number when there are any (never dropped on a suggestion, and never saying who made it: the software or an assistant can). Confirming or keeping such a copy after the build fails `review_scope_stated`, so the draft is built again. While words we unticked for the expert (migration 0384, `core/contracts/focus.unticked_for_you_count`) wait to be confirmed, one more row, `words_confirmed`, comes before these and fails, with a way to the issues; signing asks again; words of an issue taken out since still count, because the confirmed version still names it; the next confirm clears it, and with no issue left the expert puts one back or adds one first (`test_report_focus_words_unticked.py`). S17 names and explains these checks, counts in entries, folds away the list of pages to read (at most fifty links to the reader) and gives each failure one link to where it is put right; S18 offers "Check my report again" when signing is refused with `final_check_needed` or `final_check_failed`. No percentage or claim about how well the searches work appears in this slice's words (`Report.test.tsx`). "Entries by year" never states a year for an entry whose date is still to check (a served report is locked): those are counted as "date to check". The rule is the reader's (`record_entries.checked_date_entries`): once every fact that dates the entry is checked, it counts under its year.

## Page manifest and signable check (ADR 0050 section 4; built, behind `PIPELINE_PROGRESSIVE_READY`, off by default)

Migration `0623_report_page_manifest.sql` (table `report_page_manifests`; two columns on `final_check_runs`).
- `report/manifest.py`: `build_manifest` makes one row for every page from the shared contracts (`page_states`, `page_reviews`, the read log, `citable_facts`) and the draft's own citations and pictures; `signable` lists what is open; `statement` writes decision 0039's statement from the same rows. A row's `citable_facts` counts the facts a report may cite, not every fact on the page (no contract gives that count case-wide). Regions are read in one query for all the pages the draft relies on. A failed page the named expert checked by eye is stated as that, and not also as unread.
- The final check stores the revision and manifest hash; `GET .../final-check/latest` answers `processing.open`. Signing takes the revision under its shared lock, refuses another one (409 `processing_changed`) or anything open (409 `not_signable`), and stores the manifest.
- With the flag on, every report of a case processed progressively has the "What I reviewed" appendix; focused review adds its issues, spot check and sort facts between the manifest's lines. `all_pages_read` no longer fails just because the appendix is there.
- A case never processed progressively (`processing_state` empty) behaves exactly as with the flag off: no gate, no open list, the same statement and the same comparisons (`manifest.progressive` decides it for all of them).
- A failed page is disclosed and never cited: a citation on one is open (`failed_page_cited`). The named expert's latest check of the whole page by eye stands in for typing it in, in `all_pages_read` and the focused-review checks; nobody else's does.
- The statement counts only checks of the whole page, the latest for each page: the named expert's, and separately anyone else's. Pages read only through an entry are counted in their own line and not again. Regions replaced by a later run are neither open nor disclosed.
- The manifest is built again just before the seal (409 `not_signable` / `processing_changed`; nothing signed or stored). The final check stores the revision it read before gathering anything.
- The open list, the statement and the revision are compared for the named expert only: others cannot see which pages were opened.
- Other duty roles' reads stay in the manifest and its hash: an assistant reading a page after the final check means running the check again.
- A supplementary report (screen 21b) is signed by slice G's own route and does not pass through this gate.

## Clips in the report (decision 0040; built)

Migration `0614_report_clips.sql` (this slice's range). Sections carry `clip_refs` next to `citation_refs` (`report_section_texts`, `report_section_versions`); `report_builds.clips` records the figures printed; `app.clip_rows(case, ids)` (security definer) lets the worker read clip rows without a grant on `app.clips`.
- Save: `PUT /report/sections/{key}` takes `clip_refs` and answers 409 `clip_markers` (`problems: [{code, marker}]`, each code with its own plain sentence on S16) or `clip_unknown`.
- Build: `assemble.py` makes `Figure` blocks from `[[clip:n]]` in sections and in opinions (`opinion_clip_refs(opinion)`, read from the opinion's `clip_refs` field when slice E adds it; absent means none). One figure counter runs over the whole report. `docx_out.py` and `pdf_out.py` print the picture, its name and page (wording from the jurisdiction pack, `report.yaml` `figure_wording`, never in code) and the caption; an unusable clip prints `[?]` and takes no number. Expert captions are never sent to the AI (T-17 skips figure paragraphs, via `report_builds.clips.figures[].para_no`). `S16` refetches the clips when the tab or window comes back (no polling).
- Check and sign: `clips_resolve` (failed) and `clips_read` (warning) rows only when the build has clips; run output gains `warned` and `warned_count`; signing re-opens each printed picture (409 `clip_unavailable`) and freezes the figures in the snapshot (kind `clips`).
- Screen S16 gets the clips panel beside the sections and `ProseWithFigures` in the section editor; S17 shows "worth a look" apart from failures.
- Shared with slice E: `known_clips` in `app/core/contracts/clips.py` (one copy).
