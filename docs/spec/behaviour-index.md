# Behaviour index

One line per table, answering the behaviour questions in plain words: who owns it, who can change it, how many there can be, how it changes over time, and what happens when a person leaves or the case is deleted. `scripts/check_spec.py` fails if a table in `docs/architecture.md` section 4 has no line here. Detail lives in section 10, `permissions.md` and `state-machines.md`.

"Named" = the case's named expert. "Org admin" = owner or admin of the organisation that owns the case. "Case deletion" = removed with the case and its key destroyed (crypto-shredded).

| Table | Owner | Who can change it | How many | Over time | Leaving / deletion |
|---|---|---|---|---|---|
| `people` | Foundation | The person | One per person per cell | Email change needs both addresses; closure keeps sign-in for served cases; `must_change_password` (migration 0036) blocks every other route until they choose their own password, changed only through `app.password_changed()` and `app.support_new_password()`; a signed-in session cannot insert its own row (only `app.ensure_person()` at first sign-in), change `email` (only `app.confirm_email_change()`) or reopen a closed account (migration 0067) | Closed account: kept while any served case they're named on exists |
| `experts` | Foundation (C fills) | The person | 0 or 1 per person | Edits never touch signed reports (snapshots) | Kept with the person |
| `expert_roles` | C | The expert | Many | Edit freely; snapshot at signing | With the person |
| `expert_training` | C | The expert | Many | Edit freely; snapshot at signing | With the person |
| `report_templates` | C | Person, or org admin for org templates | Many per owner; `version` rises | Replacing makes a new version; reports keep theirs | Org template stays with the org |
| `declarations` | C | The expert | One per jurisdiction per kind | Locked after first served report; later edits are new rows | With the person |
| `signatures` | C | The expert | Many; latest used | New image is a new row; snapshot at signing | With the person |
| `sessions` | Foundation | The person (revoke) | One per device | Expire on inactivity | All revoked on password reset or closure |
| `mfa_recovery_codes` | Foundation | The person (regenerate) | 10 at a time | Each used once; regenerate replaces all | Deleted on closure |
| `password_change_attempts` | Foundation | Person (own row, password change route; counted in a transaction of its own) | One per person | Failures counted in a 15-minute window; 5 give 429 `too_many_attempts`; reset on success; no delete | Deleted with the person |
| `mfa_attempts` | Foundation | System (verify and recovery routes) | One per person | Failures counted in a 15-minute window; reset on success; last accepted code kept 90 seconds | Deleted on closure |
| `email_changes` | Foundation | The person (step-up) | One pending per person; a new request cancels the old | Waiting → completed when both addresses confirm; links expire after a day | Deleted on closure |
| `organisations` | Foundation (O for teams) | Owner/admin | Personal: one per person; teams: any | Closure only when no open cases | Served cases outlive closure until retention |
| `memberships` | Foundation (O) | Owner/admin; the person can leave | Many per person; one active per person per org | active → ended; never deleted | Ending removes org access except named cases |
| `invites` | O | Owner/admin (step-up); only an owner invites an owner; accepted by the invited email only | Many | pending → accepted/cancelled/expired; used once | Expire after 7 days; pending ones cancelled when the organisation closes |
| `billing_profiles` | O (personal ones in F) | Person or org owner | One per issuer | Number sequence never skips; edits don't touch sent invoices | Kept with sent invoices for tax |
| `notification_preferences` | Foundation | The person | One per person per org | Edit freely | Deleted with the membership |
| `support_access_grants` | O (table created by foundation, migration 0030) | Named expert grants or revokes; only `revoked_at` changes | Any; one active per case (O's route) | Expire after 24 hours, checked on every read; a revocation is final | Kept after case deletion (record of consent, ids and a code only); opens nothing on a deleted case |
| `custody_transfers` | O (table and access rule created by foundation, migration 0032) | Support staff record (their own name, served cases only, flag `support_custody_transfer`); only `revoked_at` changes | Any; each opens the case read-only to its custodian | active → revoked (final) | Kept after case deletion (who holds the records; ids, dates and a short note about the expert) |
| `case_replacements` | Foundation (O's replacement route calls it) | Organisation owner/admin through `app.create_replacement_case()` only | One per replacement case; a served case has one not deleted (asking again returns it, migration 0034) | Never changes | Kept after deletion of either case (record of consent) |
| `support_staff` | Foundation | Operators by hand in SQL (`docs/ops/support-staff.md`); never the app | One per person | Added; removed by setting `removed_at` (never deleted) | A removed person's grants stop working at once; only current staff get the console look-ups (migrations 1006, 1011, 1020) |
| `support_accounts` | O (migrations 1012, 1013) | Current support staff, through `app.support_create_account()` / `app.support_new_password()` only (Idempotency-Key, no fresh MFA, ADR 0023); the app never touches the table | One per person created; 20 per staff member per hour, refused attempts counted, one create at a time per staff member (lock) | invited → active (derived: the person has chosen their own password and completed MFA) | Kept; the person and their practice are theirs |
| `cases` | Foundation (C fills) | Named expert; org admin for admin fields | Many per org | State machine; on hold flag; named expert fixed after serving; a signed-in session cannot change `bundle_id` or `organisation_id`, nor name a `bundle_id` when it creates a case (the case gets its own bundle; migration 0067); settled_at and closed_at set by the system | Case deletion; legal hold blocks |
| `case_members` | C | Named expert or org admin | Many per case | Added and removed with dates, history kept | Removed when membership ends unless named |
| `case_parties` | C | Named expert or assistant | Many | Editable until served; then additions only (edit or removal refused, 409) | Case deletion |
| `case_instructing_parties` | C | Named expert or assistant | One or more (joint) | Change of firm = new row with dates | Case deletion |
| `case_links` | C | Named expert | Many | Add or remove; needs access to both cases (the other answers not found); never shares data | Removed when either case is deleted |
| `instruction_versions` | Foundation table (0019), C fills | Named expert or assistant | Many, ordered | Append only | Case deletion |
| `case_instructions` | C | Named expert or assistant | One per oral instruction version | Words replaced while the version is unlocked; never deleted | Case deletion |
| `case_subject_identity` | C | Named expert only (assistants and viewers see only whether it is recorded) | One per case | Replaced on each save; sealed bytes | Case deletion (purge order, case key destroyed) |
| `case_subject_keys` | C | Named expert or assistant | One per case | Replaced when the identifier changes; keyed hash only | Case deletion |
| `conflict_answers` | C | Named expert | One per question | Changed in place (version rises); snapshot at signing | Case deletion |
| `conflict_answer_history` | C | Database trigger on `conflict_answers` (no direct writes) | One per answer given or changed | Append only; same answer again adds nothing | Case deletion |
| `conflict_declarations` | C | Named expert | Many; latest is current | Append only | Case deletion |
| `case_withdrawals` | C | Named expert (step-up) | One per case | Append only | Case deletion |
| `questions` | C | Named expert | Many per instruction version | The expert can correct the words of a question they added, or remove it (`removed_at`: kept, hidden) if it was never in a confirmed set and has no opinion or range note. Each confirmed question remembers the issue it gave (`seeded_issue_id`). Locked with the set (answer parts and expertise source too); reopened by new instructions before serving | Case deletion |
| `assumptions` | C | Named expert | Many | Lock and reopen with the question set | Case deletion |
| `instruction_extractions` | C | Worker (`extract_questions`) | One per letter version | Append only; counts only | Case deletion |
| `prefill_suggestions` | C | Worker (T-04); named expert or assistant decide | Many per letter version | Decided once (accepted/dismissed); never applied by the server | Case deletion |
| `prefill_runs` | C | Worker (`prefill_case`) | One per run | Append only; counts only | Case deletion |
| `bundles` | Foundation (ADR 0034) | Created with a case; never edited directly | One per case, shared when a case points at another's | `page_count` rises as pages are added; `page_high_water` only rises (database trigger) so a page number is never handed out twice | Outlives its creating case; a case cannot cascade-delete a bundle another case still points at |
| `documents` | Foundation (A) | Named expert or assistant (upload) | Many; bundle versions | Never edited after hashing (the worker re-checks the checksum and the part count when it first reads the file, else `unreadable_reason` = `altered`; database trigger: checksum, bundle, kind and filename fixed, file only cleared, page count set once); provenance editable | Belongs to the bundle, not the case (ADR 0034); deleted only when every case pointing at its bundle is deleted |
| `document_scans` | A | Worker | One per document | Scan result set once; split time set once | Case deletion |
| `document_parts` | A | Worker | Many per email or zip | Insert only | Case deletion |
| `exhibits` | A | Named expert or assistant | Many | Listed only | Case deletion |
| `pages` | Foundation (A, B) | Worker; named expert for flags | Many | Number, document and `source_page_index` permanent (the API cannot write what a page was read from); `content_sha256` fingerprints the page file and is checked at every read; quarantine, replacement, rotation (also set once by auto-straighten) per state machine | Belongs to the bundle, not the case (ADR 0034); quarantined images deleted earlier |
| `page_analysis` | A | Worker; named expert or assistant for duplicate review | One per page | Worker notes (`read_failure` and `refusal_codes` are codes only); duplicate review with If-Match (only a confirmed copy is set aside); cleared when a quarantined page is deleted | Case deletion |
| `page_embeddings` | A | Worker | One per page | Remade only when the embedder changes; made from stripped text | Case deletion |
| `entry_embeddings` | A | Worker (`score_focus`, only for a version that froze the meaning search per entry) | One per record entry | Made when a sort needs it, from stripped text; deleted when the entry's page or words change; remade when the embedder changes | Goes with its entry and with the case (purge order 9021) |
| `pipeline_runs` | A | Worker | One per bundle job cut into page batches | State machine "Pipeline run"; closed by a newer bundle job only when its parent is paused, failed or stopped | Case deletion (first in the purge order) |
| `pipeline_batches` | A | Worker | Many per run | A child is set once; completed once | Case deletion (first in the purge order) |
| `page_quarantines` | A | Worker or case member suggests; only named expert confirms or undoes | Many per page; one open | State machine in the database; image and text deleted once told or after the pack's days | Case deletion |
| `documents.split_of_page_id`, `pages.split_of_page_id` (columns, ADR 0019) | A | Named expert or assistant (page.replace) | One split per page | Set once when the halves are numbered; the original keeps its number, facts and reads | Case deletion |
| `page_replacements` | A | Named expert or assistant (page.replace) | One per page; one per copy | Link set once; nothing moves by itself | Case deletion |
| `ocr_words` | A | Worker; re-run on rotation | Many per page | Replaced only by rotation or opt-in reprocessing | Belongs to the bundle, not the case (ADR 0034) |
| `facts` | Foundation (A writes, B verifies) | Worker suggests; only named expert verifies | Many per page | Never deleted; `version` rises on change; `withdrawn_reason` tells a system withdrawal (`reread`, `replaced`, `split`) from the expert's "not right"; setting a page aside and undoing it write a `fact_verifications` row (reasons `page_set_aside`, `quarantine_undone`); state machine in the database; citable only when verified or edited on a page the named expert has read | Case deletion; `date_basis` is `printed`, `printed_century`, `line_above` or `please_check`; the expert's verify or correct overrides it (ADR 0017) |
| `fact_verifications` | B | Named expert (append only); the reading job adds `remapped` rows with no person (0207) | Many per fact | Append only | Case deletion; chain head on certificate |
| `second_readings` | B | The expert who asked (page.transcribe) | One per page; asking again resets it | Status moves queued to done, refused or failed; lines sealed | Case deletion (just after `transcript_views`) |
| `transcript_views` | B | The person reading by transcript (own rows) | Many per entry per person | Append only | Case deletion (just after `page_reads`) |
| `page_pictures_served` | B | The server, when a person is sent a full-size page picture (own rows) | One per page per person | Never changed; the entry read needs it (rule 3) | Goes with the page |
| `page_reads` | B | Anyone who reads; only named expert's count for citing | Many per page per person | Append only, hash-chained | Case deletion; chain head on certificate |
| `fact_flags` | B | Named expert (`points`); the reading job adds `recheck` with no person (0205), removed when the expert checks the fact again | Many | Add or remove | Case deletion |
| `word_corrections` | B | Named expert only (`fact.verify`), while changing a fact | Many per page; one current per word | Never deleted by the app; a later reading of the same words, or new words for the page (slice A's reading job, 0211), sets `superseded_at`; other checked facts on the words of either reading that it no longer shows are flagged `recheck`; refused (409) on words a served fact cites | Goes with its page on case deletion (no case_id, decision 0018); deleted by `purge_quarantined_page` (0211) |
| `page_turns` | B | Named expert or assistant (`page.rotate`), turning a page on screen 09 | One per page | Replaced by the next turn; never deleted by the app; display only (no reading again, words and facts unchanged) | Goes with its page on case deletion (no case_id, like `word_corrections`) |
| `clips` | B | Named expert or a case member with `page.read`, clipping a region of a page on screen 09 | Many per page | Only the name and `removed_at` change; the picture and region never do; removing hides it, never deletes the picture | Goes with the case (picture and row) on case deletion |
| `page_transcriptions` | B | Written with each typed transcription by the person with `page.transcribe` (0228) | Many per page | Append only; never changed, removed only with its page | Goes with its page on case deletion (no case_id) |
| `page_changes` | B | Written with each change of relevance or clearer copy by the person with `page.transcribe` (0228) | Many per page | Append only; never changed, removed only with its page | Goes with its page on case deletion (no case_id) |
| `fact_flag_history` | B | Written by the database when a `fact_flags` row is deleted (0228) | Many per fact | Append only; never changed, removed only with its fact | Goes with its fact on case deletion (no case_id). Case-level: read only through the fact's case (0228) |
| `transcript_files` | B | Written by the export job that built the file (0229) | One per export job | Append only; never changed; removed only with its job | Goes with its job on case deletion (no case_id) |
| `page_notes` | B | Each person for themselves (`page.read`), bookmarking or noting a page on screen 09 | One per person and page | Replaced by the next save; removed when bookmark and note are both cleared; only its owner sees it | Goes with its page on case deletion (no case_id, like `page_turns`) |
| `missing_items` | A | Worker suggests; named expert or assistant updates | Many | State machine | Case deletion |
| `record_gaps` | A | Worker; named expert confirms | Many | Recalculated when records are appended | Case deletion |
| `record_entries` | A | Worker (`extract_entries`, `retry_unread_pages`, T-07b) | Many per page | Replaced when the page is read again | Belongs to the bundle, not the case (ADR 0034) |
| `entry_focus_scores` | A | Worker (`score_focus`, only while focused review is on for the case: flag `focus_filter` and the expert's choice) | One per entry and focus version | Rewritten when the entry is scored again; switching the case off deletes none; nothing is hidden by it | Ids and numbers only; goes with its entry and with the case (purge order 9012) |
| `entry_focus_raises` | A | Worker (`score_focus`), one search at a time | Many per entry and focus version: one per search and place found | A search that runs again replaces its own rows for the entries it looked at; never another search's, and a failed search removes none; a row never lowers an entry | Ids and keys only; goes with its entry and with the case (purge order 9020) |
| `focus_route_runs` | A | Worker (`score_focus`) | One per focus version and search | Replaced when the version is sorted again; the worker cannot delete one | Counts only; goes with the case (purge order 9020) |
| `focus_spot_checks` | B | Named expert (`focus.spot_check`) draws and answers | One per case and focus version | An answer is never changed; a drawn entry that is gone or whose page is set aside and has no answer is replaced from the same pile (or the draw shrinks only when the pile has no other live entry, and grows back to the sample size when entries can be read again), so the expert can always finish; the database refuses a change that drops an unanswered readable entry or adds an entry that is not this case's or is in another pile (0234); the view says `intended_size` and `drawn_size` so a short check is visible; a new focus version gets a new draw and the earlier one stays on record; the size it was made with is kept (a hundred, or empty for the old five) and never changed, and a must-read entry cannot be added (0239); words added in a check wait until it is finished and are applied once, together | Ids, answers and the expert's own words only; goes with the case (purge order 9013) |
| `instructing_party_requests` | A | Named expert or assistant drafts; named expert sends | Many | Sent ones never edited (append only, hash-chained) | Case deletion |
| `pipeline_job_retries` | A | Database function only (`app.requeue_failed_job`, migration 0144); no role reads it | One per failed job a person has retried | Count only goes up; capped at 5 | With the job |
| `case_processing` | A | Named expert or assistant (case.upload) | One per case | Cancel and reprocess opt-in set and cleared; opened email kept until confirmed sent | Case deletion |
| `fact_question_links` | D | Named expert | Many | State machine; stale when fact or question changes | Case deletion |
| `check_config` | D | The expert | One per check per expert, including checks they add | Edit freely | With the person |
| `findings` | D | Worker; named expert decides | Many | Decisions kept across re-runs; gone, never deleted; decided gone stays listed | Case deletion |
| `check_runs` | D | Worker | One per run | Append only | Case deletion |
| `case_guideline_versions` | D | API when first shown; worker on re-run | One per guideline version per case | Fingerprint kept; a change shows a notice until checks run again | Case deletion |
| `availability_overrides` | D | Named expert | One per fact | Latest wins; history audited | Case deletion |
| `consultation_notes` | D | Each case member allowed to add notes | One per consultation per person | Private to its author; edit freely | Case deletion |
| `guideline_versions` | D | Pack release (overlay `guidelines.yaml`, ADR 0016) | Many; one set per overlay pack version | New pack version per change; cases record theirs | Shared, never deleted |
| `comments` | D | Any case member (own comments) | Many | Edit own; resolve | Case deletion; may be disclosable |
| `points` | E | Named expert | Many | State machine; stale on fact change | Case deletion |
| `range_notes` | E | Named expert | One per question | Edit freely | Case deletion |
| `relevant_facts` | E | Worker; named expert dismisses | One per question and fact | State machine | Case deletion |
| `witness_claims` | E | Worker; named expert confirms | Many per statement | State machine | Case deletion |
| `witness_comparisons` | E | Named expert asks; worker finishes | One per request | State machine | Case deletion |
| `opinions` | E | Named expert only | One per question | ETag on every save; versions kept, each with the clips placed in it (`clip_refs`) | Case deletion |
| `opinion_versions` | E | System on save | Many | Append only | Case deletion |
| `lint_issues` | E | Worker; named expert dismisses | Many | Recalculated on save; dismissals kept | Case deletion |
| `opinion_lint_checks` | E | Named expert's lint request | One per opinion | Replaced on each lint request; stale once the text is saved again | Deleted with its opinion |
| `report_versions` | F (table and lock trigger: Foundation) | Named expert builds, signs, serves | Many per case | Locked after signing (database refuses changes, 409 `locked`); withdrawn never deleted | Case deletion only |
| `report_snapshots` | F | System at signing (F; G for a supplementary report or answers) | Several per signed version | Never change | Case deletion |
| `report_paragraphs` | F | System at build (includes the generated `review_scope` appendix when the focus is confirmed and focused review is on for the case: flag `focus_filter` and the expert's choice) | Many | Locked with the version | Case deletion |
| `citations` | F | System at build from opinions | Many | Snapshot of the fact; "changed since cited" check | Case deletion |
| `report_servings` | F | Named expert | One per recipient | Never edited; corrections are new rows | Case deletion |
| `final_check_runs` | F | System | Many | Append only; with a confirmed focus the results hold `core_read_in_full`, `review_scope_stated` and `spot_check_done` in place of `all_pages_read` | Case deletion |
| `spot_checks` | F | Named expert sends; colleague answers | Many | Link expires after 7 days; five wrong codes lock it; answers kept once | Case deletion |
| `spot_check_address_tries` | F | System (the colleague's signed-out routes) | One per address | Tries counted in a 15-minute window; over 20 refused (429) | Deleted a day after its window starts |
| `report_settings` | F | Named expert or helper (`report.build`) | One per case | Editable | Case deletion |
| `report_section_texts` | F | Named expert (`opinion.write`) | One per section | Editable with If-Match; frozen into each build | Case deletion |
| `report_section_versions` | F | System (trigger on each section save) | One per save of a section | Never change | Goes with its section text at case deletion |
| `report_builds` | F | System at build | One per draft (with the figures it printed, decision 0040) | Never change; refused once its version is locked | Case deletion |
| `time_entries` | F | Person who worked; named expert adjusts | Many | Editable until invoiced | Case deletion; invoice keeps totals |
| `time_estimates` | F | Anyone with `invoice.create` (named expert) | Many per step; newest counts | Append-only (never changed or deleted) | Case deletion; invoice keeps the amount |
| `invoices` | F | Issuer (named expert or org admin) | Many | Immutable once sent; state machine | Kept for tax beyond case deletion as metadata only (no patient data) |
| `credit_notes` | F | Issuer | Many per invoice | Immutable | As invoices |
| `invoice_payments` | F | People who record payments on the case | Many per invoice | Insert only; their sum is the invoice's paid amount, never above total less credit notes | Goes with its invoice (cascade) |
| `court_directions` | G | Named expert or assistant | Many | Append only | Case deletion |
| `deadlines` | G | System from pack or direction; named expert edits | Many | Every change in `deadline_changes` | Withdrawing the case cancels open ones (`cancelled_at`, then frozen); closed cases get no new pack deadlines; case deletion |
| `deadline_changes` | G | System | Many per deadline | Append only | Case deletion |
| `hearings` | G | Named expert or assistant | Many | State machine; adjournment links the new date | Case deletion |
| `written_question_rounds` | G | Named expert or assistant | Many | State machine | Case deletion |
| `written_questions` | G | Named expert answers | Many per round | State machine; locked when served | Case deletion |
| `opposing_reports` | G | Named expert or assistant registers; worker checks | One per document | Checked once; checked_at set by the worker | Case deletion |
| `opposing_claims` | G | Worker; named expert confirms | Many | State machine; result hidden until the viewer has read our page | Case deletion |
| `report_changes` | G | Named expert | Many | Go into a supplementary report | Case deletion |
| `expert_meetings` | I | Named expert | Many | State machine | Case deletion |
| `expert_meeting_participants` | I | Named expert | Many per meeting | Add or remove before signing | Case deletion |
| `agenda_versions` | I | Named expert or assistant | Many per meeting | Append only | Case deletion |
| `agenda_items` | I | Named expert | Many per agenda version | Own positions editable until signed | Case deletion |
| `court_bundles` | I | Named expert or assistant | Many versions | State machine; superseded kept | Case deletion |
| `concordance` | I | Worker; named expert confirms | One set per court bundle version | Recomputed per version | Case deletion |
| `concordance_history` | I | Named expert (each change to a trial page number) | Many per concordance row | Append only | Case deletion (with its row) |
| `trial_pack_settings` | I | Named expert | One per case | Edited with If-Match | Case deletion |
| `readiness_replies` | I | Named expert writes; case members read | One per question | Rewritten in place, version counted | Case deletion |
| `trial_notes` | I | Named expert | One per distinct sentence | Choice may change; never sent | Case deletion |
| `trial_packs` | I | Named expert | Many per hearing | Stale when new material arrives | Case deletion |
| `offline_packages` | I | Named expert | One per device per hearing | Expire; revocable; stale when new material arrives | Expire; deleted with the case |
| `legal_holds` | H | Named expert or org owner | Many; any active blocks deletion | State machine | Released before deletion can run |
| `deletion_certificates` | H | System | One per deleted case | Never change | Kept (no patient data) |
| `deletion_ledger` | Foundation (H writes, through `app.purge_case`) | System | One per deleted case | Append only; replayed after restore (`app.replay_deletion_ledger`) | Kept |
| `case_keys` | Foundation | System only | One per case | Never updated; destroyed at deletion by `app.destroy_case_key` (worker, in the case's own job) | Destroyed at deletion |
| `jobs` | Foundation | System | Many | State machine; one case-changing job at a time per case; waits while its case is on hold; requested_by set by the system; step counts are whole numbers, never text; a failed processing job goes back to queued only through "Try again" (`app.requeue_failed_job`, slice A), which counts attempts again from none; a paused retry of the unread pages goes back to the queue only through "Try again" (`app.resume_paused_job`, slice A), marked `resuming` until the worker picks it up; a job left `running` after the worker's connection dropped is put back, or failed when out of attempts, by the worker's sweep (`app.requeue_orphaned_jobs`, migrations 0134 and 0135; a `queued` job with no queue row, not waiting on a hold, is given one) | Metadata kept 90 days |
| `job_kind_actions` | Foundation | Migrations only | One per job kind | Read-only reference | Kept (no patient data) |
| `job_lock_scopes` | Foundation | Migrations only | At most one per job kind | Read-only reference | Kept (no patient data) |
| `job_steps` | Foundation | Worker | Many per job | Insert only; a finished step is skipped on retry | With the job |
| `deferred_work` | Foundation | Database functions only (`app.defer_work` from the request, `app.take_deferred_work` and `app.finish_deferred_work` from the worker, migration 0073); no role reads or writes the table | Many; at most 500 waiting per person | Written in the request's transaction; waiting -> done, failed (8 tries, backoff 30 s x 2^n up to an hour) or expired; contents sealed under the cell key and gone when it ends; nothing patient-related | Deleted a week after it ends; at most 7 days waiting |
| `ai_request_slots` | Foundation | Worker only (app_api has no access) | Many per job | Insert on request; `granted_at` set once, never changed after; `in_flight` set on grant and cleared when the call ends; the per-minute and in-flight counts cover the whole account through `app.ai_slots_in_use` (0056); the job least recently granted goes next among those waiting | With the job |
| `job_support_actions` | Foundation | Support staff, through `app.support_job_action()` only | Many per job | Insert only; written only with a resume or requeue that happened | With the job |
| `scheduled_runs` | Foundation | Worker | One per schedule per date | Insert only; claimed once per date | Kept (no patient data) |
| `uploads` | Foundation | Case uploaders (`case.upload`) | Many per case | State machine (open → finalizing → complete; or cancelled, expired, failed); chunks only while open, each with its SHA-256; `complete` returns 202 and the `finalize_upload` job checks every part and the whole file, a mismatch closes it as failed, a missing part reopens it; daily sweep expires unfinished uploads after 7 days and deletes their chunks; the job publishes `DocumentUploaded` (with `append`) in the same transaction as the document | Case deletion |
| `notifications` | Foundation | System; the person marks read | Many | Read state only; held while the case is on hold | Deleted after 1 year; case ones with the case |
| `feature_flags` | Foundation | Avodeck staff | One per key per scope | Edit; audited | Removed when the feature ships |
| `audit_log` | Foundation | System (append only) | Many | Hash-chained, time stamped by the database, update and delete refused by trigger, re-verified by a worker sweep; a signed-in session may name a case only if it is the named expert, a current or removed member of that case, or has case access now (an organisation owner or admin for administrative actions), and an organisation only if it belongs or belonged to it; being a former organisation member alone does not allow naming a case; support staff excepted (migration 0067) | Pseudonymised metadata kept 6 years after case deletion |
| `idempotency_keys` | Foundation | System | One per person per key | Replaced only after it expires | Expired after 24 hours |
| `rate_limit_hits` | Foundation | System | One per person per endpoint | Counted by one upsert per request, after it ends; a new minute resets the count; closed to the app roles (only `app.rate_limit_hit()` writes) | Removed with the person |
| `ai_calls` | Foundation | System | Many | Append only, no content; names its job and, for reading a page, the service's API version | Metadata kept 13 months |
| `chain_checks` | Foundation | Worker sweep (`verify_audit_chain`, `verify_case_chains`) | One per chain | Cursor moved on each round; counts only | Kept |
| `case_purge_marks` | Foundation | The purge function only (`app.purge_case_rows`) | One per case while it is purged | Written and removed inside the purge's own transaction; closed to the app roles | Gone when the purge ends |
| `transcripts` | Foundation (dictation kit) | The speaker | Many | Kept only if the expert keeps them | Case deletion |
| `may_matter` | G | Worker; named expert marks seen | Many | Seen state only | Case deletion |
| `focus_issues` | 0 (C fills it) | Named expert; worker suggests from the letter; each confirmed question also gives one while focused review is on (never twice for the same words, a removed one stays removed) | Many per case | suggested → confirmed / edited / removed; letter words kept beside any edit. Flag `focus_filter` and the expert's choice | Case deletion |
| `focus_terms` | 0 (C fills it) | Named expert; the model may suggest (flag `focus_ai_terms`) | Many per issue | suggested → accepted / removed; only accepted words are used | Case deletion |
| `focus_settings` | C (0391; period columns 0, 9019) | Named expert (`focus/index-date`, `focus/period`) | One per case | Set or cleared; a change waits for the next confirm, then it is in the new version | Case deletion |
| `focus_case_choices` | Foundation (0087; C writes it) | Named expert (`question.confirm`) | One per case | Switched on or off, any time; no row means the expert's account default, then off. A switch never deletes a focus version | Case deletion (purge order, 9016) |
| `focus_versions` | 0 (C writes it) | Named expert (`focus/confirm`) | One per confirmation | Append only; a new version for every change; earlier versions kept for the report | Case deletion |
