# State machines

Every status column in the data model changes only along the arrows below. Transitions are enforced in each slice's `service.py`, and **also in the database** with a trigger, so a bug or a direct SQL write cannot skip a step. Any other transition returns 409 `conflict`.

Each table lists: from → to, who or what triggers it, the guard (what must be true), and the side effects.

## Case (`cases.status`)

```
draft ──process──▶ processing ──done──▶ active ──serve──▶ served ──settle──▶ settled ──archive──▶ archived
  │                    │                  │                 │                    │                  │
  │                    └─fail─▶ active*   │                 └─(new material)─────┘                  │
  └──────────────────────────────────── delete (retention due or delete_now) ──────────────────────▶ deleted
archived ──reopen──▶ active (if not past delete_after)
```

| From → to | Trigger | Guard | Side effects |
|---|---|---|---|
| draft → processing | Expert presses "Prepare my bundle" | At least one records file on the case that the virus scan has not refused (else 422 `invalid`, field `records`). The worker also makes this move when a file added without the press has been cut into pages | Enqueue `process_bundle`; audit |
| processing → active | Worker | Job finished (with or without unreadable pages) | "Bundle ready" email; Today item |
| processing → active* | Worker | Job failed after retries, or was stopped or paused for a person after pages were cut (housekeeping sweep `pipeline_settle_cases`, which also opens cases left behind). A pause the worker resumes by itself stays `processing` | Case opens with a "processing problem" banner and a retry button; no data lost. A case with no numbered pages opens too, but only when the latest bundle job after "Prepare" finished or failed (for example the scan refused the only records file): the bundle screen and Case home then say no pages could be read and offer to add the records, never that the bundle is ready, and no "Bundle ready" email is sent (F144) |
| active → served | `POST …/report/versions/{v}/serve` 🔒 | A locked report version exists | `report_served` event; deadlines (G) |
| served → served | New material, questions, supplementary report | — | Stays served; new versions link via `prev_version_id` |
| served/active → settled | Expert (`case.settle`) | — | Retention clock starts: `settled_at` set by the database |
| settled → archived | Expert (`case.archive`) or 30 days after settled (daily close run) | — | Read-only; `settled_at` kept |
| archived → active | Expert "Reopen" (`case.reopen`) | Before `delete_after`; no legal hold needed | Audit; `settled_at` cleared |
| settled → active | Expert "Reopen" (`case.reopen`; settlement fell through, new questions) | Before `delete_after` | Retention clock stops (`settled_at` cleared); restarts from the latest settlement |
| draft/processing/active/served → withdrawn | `POST …/withdraw` 🔒 `{reason}` (expert withdrew, discharged, evidence not permitted, conflict) | — | Served reports stay locked; deadlines cancelled; retention clock starts; draft note to instructing parties. The reason is kept encrypted in `case_withdrawals`; withdrawing twice returns 409. Slice C moves the status and publishes `CaseWithdrawn`; slice G cancels the case's open deadlines and C reports how many (`deadlines_cancelled`), and slice H starts the retention clock (`delete_after` needs `case.retention`) |
| withdrawn → archived | Expert or 30 days after | — | Read-only |
| any → deleted | **Blocked** while an active `legal_holds` row exists | — | Deletion job skips the case and notifies the named expert |

**On hold** is a flag, not a status: `on_hold` true/false on draft, active or served cases. While on hold, reminders and deadline alerts pause and processing jobs queue; nothing is deleted. A job of a held case stays `queued` with `error_code` `case_on_hold` (kinds that deal with the hold themselves, the export and the deletion run, still run, and so does `reconcile_review`, which only writes the case's review rows, so read pages stay open), and messages about it are kept back (`notifications.held_at`). Cleared by `…/resume`, which releases them (`app.release_case_hold`, migration 0022). Setting or clearing it needs `case.hold` (named expert or assistant; the database checks the column, migration 0019).
| any → deleted | Daily deletion job or `delete_now` 🔒 | `delete_after ≤ today`; `delete_now` (`case.delete_now`) only on a case never served, checked by `app.cases_actor` | `app.purge_case` removes every row (served reports too) and leaves the case row as a tombstone; crypto-shred, certificate, `deletion_ledger`; terminal |

## Page (`pages`)

`pages` has no single status. These flags change independently:

| Flag | Allowed changes | Trigger |
|---|---|---|
| `bundle_page_no` | Set once, never changes (also through quarantine, replacement and rotation) | Worker at split |
| `quarantined` | false → true (expert, or expert accepting a suggestion) → false (undo, only until the image is deleted) | A |
| quarantined image and text | kept → deleted (after a logged request lists the page, or the pack's `quarantine_purge_days` pass after confirming); terminal | A |
| `superseded_by_page_id` | null → page (a clearer copy was uploaded); never back | A |
| `split_of_page_id` | null → the page a half was cut from (set once, when the halves are numbered); never back | A |
| `rotation` | any → any (expert); re-runs OCR, keeps verified facts (boxes re-mapped or flagged) | B |
| `unreadable` | false → true (worker); true → false when an expert transcription is saved, or (migration 0076) for a page lost to a failed cut or picture that a later run has cut (image set) and read for the first time (text source set, words stored); a page that was already read and found unreadable needs the transcription | A, B |
| `documents.unreadable_reason` | null → `locked`, `damaged`, `altered` (PV-07) or `too_many_pages` (worker at split; a short key, never text from the file); never back. Set once with no pages, except that the one pass (ADR 0050) may set it after numbering: the numbers reserved for the file are then never used again. `too_many_pages` (migration 0147) is a document over `MAX_DOCUMENT_PAGES` or one that would take the bundle past `MAX_BUNDLE_PAGES` | A |
| `duplicate_of_page_id` | null → page (worker suggestion or expert); page → null (expert undo). Only a page whose `page_analysis.duplicate_status` is `confirmed` is set aside; a `suggested` copy is still read, extracted and counted as a gap page | A, B Undoing also makes a duty to read that was handed to the page kept the copy's own again (focused review). |
| `source_page_index` | Set once at numbering, never changes (database trigger `pages_source_index_guard`) | A |
| `bundles.page_high_water` | Rises only (database trigger `bundles_high_water_guard`); new pages are numbered after it | A |
| `facts.withdrawn_reason` | null → `reread`, `replaced`, `split` or `duplicate` when the system withdraws a suggestion (`rejected`); cleared if the fact leaves `rejected`; never set by the API. A withdrawn fact is nobody's decision: it is not shown on its page as "Not right" and is in neither number of the step's progress | A |
| `relevance` | null → yes/background; any → any by the expert | B |
| `needs_clearer_copy` | false → true → false (expert, `PATCH …/pages/{n}`); true puts the page on the instructing-party request draft (08b) | B |
| read state | unread → read (append-only `page_reads`); never back to unread | B |

### Page state (`pages.state`, ADR 0050, migration 0169)

A new page is `cut`. Only the worker moves it (database trigger `pages_state_guard`); any move not listed, including to the same state, is refused. The one exception is the migration role's own session (`app_migrator`, not a request or a job, nor a function it owns that they call), which the backfill in 0173 uses. `state_reason` (`ocr_failed`, `extraction_failed`) is set exactly when the state is `failed`.

| From → to | When |
|---|---|
| cut → words_available | Its words were found (text layer or OCR) |
| cut → failed | OCR failed |
| words_available → extracted | Facts found and passed the server's checks |
| words_available → failed | Extraction failed |
| extracted → checked | The sweep has run |
| extracted → failed | A later step failed |
| extracted → words_available | The page is read again |
| checked → words_available | The page is read again |
| failed → cut | Retry from the start |
| failed → words_available | Retry with the words it has |

Existing pages take their state from what was stored for them (migration 0173). Each move, or batch of moves, adds one processing revision to every live case on the bundle.

`cases.processing_state` (`uploading`, `security_check`, `pages_available`, `reading`, `extracting`, `checking`, `ready`, `attention_needed`) is an internal progress marker set by the worker. It is not the case's status. With `PIPELINE_PROGRESSIVE_READY` on, the one pass sets `security_check` before it scans, `pages_available` when the first page is stored, and `attention_needed` if no file could be opened or no page could be drawn (a case with failed pages then opens as it does with the flag off, and lists them); it never moves the marker back, and never sets it on a case processed without it. The case then leaves `processing` for `active` by the move it always had. A page the pass cannot draw is `failed` (`ocr_failed`) and goes back to `cut` if a later run draws it. Redrawing a page changes no state of the case.

Page events (`PIPELINE_PROGRESSIVE_READY`, migration 0174). Each page moves on its own: `cut` → `words_available` → `checked` or `failed`, the last in the transaction that stores its rows. A copy follows the page it copies, also when that page is read again later (`failed` → `checked` and back). `processing_state` goes `extracting` → `checking` → `ready`; `ready` is set only when every page that is not set aside is `checked` or `failed` with no words still to come, and copies, gaps and missing documents have finished. A `ready` case goes back to `extracting` before any page is read or extracted again (new records, pages read again, retry, reprocess, a copy or quarantine undone). A page being read again keeps its state until its words arrive; if it then cannot be drawn it has no words to extract, so it goes to `failed` (`ocr_failed`), through `words_available` when it was `checked`. Cases that share a bundle share its pages: when one job reads or extracts them again, every other `ready` case on the bundle goes to `extracting` and comes back to `ready` once no page is waiting (`case_processing.reopened_with_bundle`). A retry or reprocess that finds pages claimed by another job pauses `busy_processing` and is handed back by the pipeline sweep.

### Facts that need resolving (`facts.needs_resolution`, migration 0170)

A set drawn from `incomplete`, `conflict`, `possible_duplicate`, `late`, empty by default. While it is not empty the fact cannot move to `verified` or `edited` (nor be checked again) and is not citable; it can still be marked not right. Undoing "Not right" or a set-aside page puts back the check the fact had before; it keeps the entry and stays not citable. The worker adds `late` when it adds or changes a fact on a page the named expert has already read, for a case with a `processing_state`. An entry is removed only when `app.fact_resolution_settled(fact, entry)` finds the event that settles it; that function (0244) looks for the reader's event made against the fact's current `result_version`: an acknowledgement for `late`, a resolution for each of the others (for `conflict`, one for every conflicting field). The events are append-only and have no status.

## Fact (`facts.status`)

```
suggested ──correct──▶ verified
    │  ╲──edit────────▶ edited ──(counts as verified)
    └──not right──────▶ rejected
verified/edited ──not right──▶ rejected
rejected ──undo "not right"──▶ what it was before: suggested, verified or edited
verified ──undo the check──▶ suggested
```

| From → to | Trigger | Guard | Side effects |
|---|---|---|---|
| suggested → verified / edited / rejected | Expert on screen 09 | Page has a `page_reads` row (else 423); edited values must pass value-in-span or new word selection | Append `fact_verifications` |
| suggested → rejected (`withdrawn_reason` = `duplicate`) | Migration 0162, once | The same fact stands more than once on the page (kind, value, words, date, date basis, details). One stays: the checked one, else the oldest. Never a checked fact, one with a `fact_verifications` row, or one any other row refers to (flag, note, comment, link, point, finding, citation, spot check, audit log), looked for again in the statement that withdraws | `version` rises; the row and what was found stay |
| verified/edited → rejected | Expert | If cited in an opinion: warn, list the citing paragraphs, require confirmation; refused with 409 `served_use_supplementary` when a served or withdrawn report version cites the fact (rule 8) | Citations marked broken; final check fails until fixed |
| rejected → the status before it (suggested, verified or edited): undo "not right" | Named expert (`undo_check`) | Page read. The earlier status is worked out from the check log (`app.fact_status_before_rejection`, migration 0240), and `facts_guard` refuses any other; so a fact never checked comes back as a suggestion, never as checked. Refused for a suggestion the system withdrew (`withdrawn_reason`). `correct` on a rejected fact is refused (409): undo first. Undoing a page set aside gives back the facts its `prior_facts` lists as checked | `version` rises; value, details, words and date stay; append `fact_verifications` (`undo`). A checked fact comes back flagged "Please check" when it had that flag, or when a word it cites was read again or read differently by the expert since (the earlier reading is not kept, so nobody can say it is the same), or when the words it cites do not show its value; its box is drawn again. A refused `correct` answers `undo_first`, an undo with no "not right" in the log `nothing_to_undo` |
| verified → suggested (undo a check) | Named expert (`undo_check`, decision 0042) | Page read; refused when the fact is cited in an opinion or a report, or is a point | `version` rises; append `fact_verifications` |
| verified/edited → same (correct again) | Expert confirms a fact flagged "Please check" (`fact_flags.flagged_for = 'recheck'`) | Only while that flag exists (else 409); the cited words must still show the value (else 422) | `version` rises; recheck flag removed; append `fact_verifications` (correct). Any other check also removes the flag |
| verified → edited, edited → edited (change a checked fact) | Expert | The value must be in the cited words, with the expert's corrected words in place (else 422); during "Please check" new `word_ids` are required (422 `words_needed`); refused with 409 `served_use_supplementary` when a served or withdrawn report version cites the fact (also for a move to the clearer copy and for Not right), and when the expert's corrected words, or a reading they replace, are cited by such a fact (rule 8: use the supplementary report); `facts_guard` 0210 allows verified → edited always | `version` rises (an opinion citing the fact then shows `changed_since_cited`); recheck flag removed if any; append `fact_verifications` (edit, old value kept, `correction_id` of the expert's reading it relies on); a reading that replaces an earlier one flags `recheck` on every other checked fact on any word of either that no longer shows its value |
| (page read again) checked fact → same status | Slice A's job after a turn or a typed-out page | Its cited words read the same in the new words under rule 2's normaliser (`provenance.atoms`) and the value still passes the provenance check | `word_ids` and `bbox` (null for typed words) re-mapped; append `fact_verifications` (`remapped`, no person). Otherwise flagged `recheck`. Every current `word_corrections` row on the page is replaced (`superseded_at`), so a fact that relied on the expert's reading is flagged unless the new words show it (0211) |
| (page) old → clearer copy | Expert moves a fact (`POST …/facts/{id}/move`) | Only to the page that supersedes its own (`superseded_by_page_id`); status kept | `version` rises; append `fact_verifications` (move, old and new page) |
| (any fact, as `app_api` or `app_worker`) value, details, cited words, status, date or date basis change | Any route or job | Cited `word_ids` are words of the fact's own page in `ocr_words` (insert and change; audit 16 PV-01). A fact moving into or out of `verified`/`edited`, or a `verified`/`edited` fact whose value, details, words, `event_date` or `date_basis` change, must come with a `fact_verifications` row for the fact in the same transaction carrying what the fact had before (`old_value`, `old_fields`, `old_word_ids`, old date and basis) and what it has now (PV-02, PV-03). A change between unchecked states and a rejected fact's purge are exempt, but for rejected → suggested, which needs its `undo` or `reset` row (0240). The quarantine set-aside and its undo, the reassignment reset, the re-map and the date repair already write their rows. Checked at commit by `facts_provenance` (0226); the sealed value cannot be text-checked in the database, `provenance.supported` does that | `fact_verifications` row (correct, edit, move, remapped, reset, undo, page_set_aside, quarantine_undone) |
| verified/edited/rejected → suggested | The case's named expert changes (reassignment before serving, S3) | Only from inside `cases_named_expert_reset` (migration 0031; `facts_guard` 0212) | An edited fact gets back the suggestion it had before the latest expert's first change (value, fields, words, box) unless its page was read again or it moved since; `version` rises; recheck flag removed; append `fact_verifications` (`reset`, no person) |
| any → (deleted) | Never | — | Facts are only rejected, never deleted (except case deletion) |

`citable_facts()` = status in (verified, edited) **and** the page has been read.

## Question (`questions.status`) and question set

| From → to | Trigger | Guard |
|---|---|---|
| suggested → confirmed / edited | Expert, screen 06 | Edited questions keep `text_verbatim` |
| question set: open → locked | `confirm-all` | Every question and assumption confirmed or edited; the server refuses with `questions_not_reviewed` while any item is still `suggested` |
| locked → open | Expert "Change the questions": a new `instruction_versions` row (the old lock is never undone) | Not yet served; questions moved to the new version return to suggested; drafts keep their links; warning shown |

Writing (screens 14 and 15) requires a locked question set (409 otherwise). A set locks once (`instruction_versions.locked_at`, `confirm-all`; 409 if already locked or nothing to confirm). A newer letter that adds nothing moves the confirmed questions to the new version and locks it straight away; one that adds a question returns them to suggested with the warning `setup.questions.warning.reopened`. After serving, nothing moves.

## Focus issue (`focus_issues.status`; decision 0039, flag `focus_filter`)

| From → to | Trigger | Guard |
|---|---|---|
| suggested → confirmed / edited | Named expert, "Issues in this case" step (screen 06b) | `question.confirm`; an edited issue keeps `text_verbatim` of the letter and stores the expert's words beside it |
| suggested / confirmed / edited → removed | Named expert | `question.confirm`; audited (`focus.issue_changed`) |
| removed → confirmed / edited | Named expert puts the issue back (the same issue, not a new one; migration 0077 allows it) | `question.confirm`; audited; a reworded issue gets the pack words of its new wording, and the pack words of the old wording are removed and marked `retired` (`focus_terms.retired`, migration 0082); rewording back offers the retired words again, unticked, like any suggested word (any tick or untick clears `retired`). An expert's own words stay as they are |
| edited → confirmed ("confirm" on an edited issue) | Named expert | Not a move: the guard has no such step, and an edited issue is already in play, so the route answers 200 with the issue as it is (same version), records nothing and changes no word |
| (new) → confirmed | Named expert adds an issue in their own words (origin `expert`) | `question.confirm` |
| (new) → suggested / confirmed | A question the named expert confirms or rewords (or adds by hand and confirms), while focused review is on for the case, or the case is switched on later (screen 06) | A question in the letter's own words gives a `suggested` issue of origin `letter` with the question's text and word ids; one reworded or added by hand gives an issue of origin `expert`, which the table starts `confirmed` (no letter span to cite; its pack words are added as for any issue the expert types). None is made when an issue already stands for the same words (same text after squashing, or a letter word in common), removed ones included; the question remembers the issue (`questions.seeded_issue_id`, migration 0393). Nothing is deleted when a question changes later |

A focus version is written from the issues that are confirmed or edited (`POST /cases/{case_id}/focus/confirm`; last of its checks, 409 `no_words` while an issue has no accepted word and the expert has not said to go on without; 409 `no_issues` if there are none, unless the case was confirmed before and has its period, when a version with no issue is written; then 422 `invalid` if no period is set, then 409 `focus_changed` if the issues, ticked words or dates are no longer what the expert was shown: the screen sends back the `fingerprint` of its `GET /focus` as `seen`, which is required). A version is never edited, and it is made only here: a change to an issue or a word (tick, untick, add, reword) writes no version and queues no scoring. The change waits until the expert confirms again, and until then `GET /cases/{case_id}/focus` says `pending_changes` (the server builds what a confirm would record and compares it with the last version; the screen is done only when nothing is pending). The confirm then writes the next version and queues `score_focus`; a confirm that finds nothing changed writes nothing, and only queues scoring again when the last scoring failed or never started. The earlier version, its scores and its spot check stay for the report. The date of the event the case is about (`PUT /cases/{case_id}/focus/index-date`) and each word's origin are part of what a confirm records: setting, changing or clearing the date is pending until the next confirm, which then makes a new version and queues scoring once; a version written before origins were kept never counts as changed because it has none. The period the expert reads in full (`PUT /cases/{case_id}/focus/period`, decision 0048) is pending in the same way. Packs or searches that have changed since the last version, and the topic a pack files a word under, are not the expert's changes: `pending_changes` stays false and `packs_updated` says so (R10-16). They wait for a confirm all the same, which is a new version and a new sort, because the packs decide what is always read in full; a version from before pack versions were kept is not a change by itself.

## Focus term (`focus_terms.status`; decision 0039, flags `focus_filter` and `focus_ai_terms`)

| From → to | Trigger | Guard |
|---|---|---|
| suggested → accepted / removed | Named expert ticks or unticks the word (every suggested word, from the pack or the model, starts unticked on screen) | `question.confirm`; an unticked word is never used for sorting. Confirming the issues never moves a word: a word nobody ticked stays `suggested`. Migration 0384 put unticked the pack words an earlier confirm had accepted by itself (accepted with no `focus.term_changed` in the audit log, and not among the words of an applied spot check), marks them `unticked_for_you` until the next confirm on the issues screen, and leaves one audit row for each case (`focus.words_unticked`, no person) |
| accepted → removed | Named expert | `question.confirm`; waits for the next confirm (`pending_changes`), which makes the new focus version |
| removed → accepted | Named expert adds the same word again, or ticks it (the word is put back, not a second row: one row per issue, topic and word; a word two topics share is put back on each) | `question.confirm`; waits for the next confirm (`pending_changes`), which makes the new focus version |
| (new) → accepted | Named expert adds a word of their own (origin `expert`), or adds one from a spot-check mark | `question.confirm`; a word the model suggested and nobody ticked is accepted by typing it; the word waits for the next confirm (`pending_changes`), which makes the new focus version and queues `score_focus` |

Every issue and word change is audited with ids only (`focus.issue_changed`, `focus.term_changed`; no wording). A term is a search word, never a fact, and is never cited.

Sorting status shown by the reader: scoring -> ready, or partial while some entries have no score for the current version (they sit in the group "Not sorted yet" until the next scoring pass), or failed. While the same version is sorted again the status is `scoring`, but the last finished order still stands and may go on being shown (`sorting_again`, see the search runs below).

## Spot check item (`focus_spot_checks.answers`; decisions 0039 and 0048, flag `focus_filter`)

| From → to | Trigger | Guard |
|---|---|---|
| unmarked → relevant / not_relevant | Named expert, reader (screen 09c) | `focus.spot_check`; the draw is seeded and made once per focus version; the entry's page must be read first; an answer is never changed |

A "relevant" mark may add a word (focus term, origin `expert`), which makes a new focus version, re-scores the entries, and starts a new sample for that version. The final check `spot_check_done` passes when a sample of a hundred entries (or every one that can be seen) was drawn for the current version and every item of it is marked; a finished check of the old five does not pass and asks for the records to be sorted again, and one with words waiting to be applied does not pass either (decision 0048) (built; reads the real `focus_spot_checks` row: an empty not-matched pile is a draw of no entries and passes, F134; no row yet does not, F132).

## Second reading (`second_readings.status`)

queued → done / refused / failed (the `second_reading` job, T-10, ADR 0030). A new request by the named expert or assistant puts any status back to queued (the old lines are cleared). `refused` means the picture could not be masked safely and nothing was sent; the reason is a code (`low_confidence`, `doubtful_word`, `identifier_unmatched`, `page_changed` and others). `failed` carries `invalid_output` or `unexpected_error`. A job writes only for the request it read. A busy model leaves the row queued and the job pauses.

## Prefill suggestion (`prefill_suggestions.status`)

suggested → accepted / dismissed (named expert or assistant, screen 04; once, 409 after). Also suggested → dismissed by the server when the case's packs change (`PATCH /jurisdiction`) for suggestions holding a pack key (party role, instructing party type, court track), since they were checked against the old packs' words. Enforced by `app.prefill_suggestions_guard`. Accepting records the choice only; the case changes when the expert saves the screen 04 form.

## Report version (`report_versions`)

```
draft ──final check passed + sign 🔒──▶ locked ──serve 🔒──▶ served
draft ──rebuild──▶ (new draft; old draft kept)
served ──correction / change of opinion──▶ new supplementary draft ──sign──▶ locked ──serve──▶ served
```

| From → to | Guard | Notes |
|---|---|---|
| draft → locked | Latest final check passed and is newer than the draft; step-up | SHA-256 of DOCX and PDF stored; row immutable from here (database trigger) |
| locked → served | Step-up; no other main report of the case is served and not withdrawn (409 `served_use_supplementary`) | `served_on`, `sent_via` |
| served → withdrawn | Step-up; reason; supplementary statement recorded | Stays locked and readable; final checks and new versions refuse to build on it |
| locked/served → anything else | **Never** (except served → withdrawn above) | Rule 8 |

Enforced by `app.report_versions_guard` and `app.report_versions_actor` (who: → locked needs `report.sign`, → served `report.serve`, → withdrawn `report.withdraw`, `docs/spec/permissions.md`): a new row starts `draft`; draft → locked needs `sha256` and sets `locked_at`; any other change to a locked row raises SQLSTATE `AVLCK`, which the API returns as 409 `locked` (`contracts.reports.ensure_unlocked()` refuses before writing). Fact and question statuses are enforced by `app.facts_guard` and `app.questions_guard` (SQLSTATE `AV409`); `version` rises on every change.

## Job (`jobs.status`)

```
queued ──▶ running ──▶ done
             │  └──▶ failed (after 3 attempts with back-off) ──retry──▶ queued
             └──▶ paused (cost guard K3) ──resume──▶ running
```

A person's stop leaves a bundle job `paused` with `cancelled`, and the cost guard leaves it `paused` with `cost_guard`; neither resumes by itself, and "Try again" moves neither. After a stop, `POST …/process` ("Start preparing" on screen 07, only on the person's click) queues a new bundle job that reads only what is not done. At the cost limit only Avodeck support resumes the job, and screen 07 says so.

A job paused because the reading service or the key service is busy or unreachable (`service_busy`, `model_unavailable`, `key_service_unreachable`, F5) is resumed by the worker itself (paused → running) after an exponential back-off (doubling from 2 seconds, 2 hours in all); if it is still paused after that, the resumed run ends `failed` (running → failed) with the pause reason as `error_code`, and the retry puts it back on the queue. A resume is not a new attempt. A job put back after its worker stalled (heartbeat stopped, F6) is not a new attempt either (`requeued_stall`, cleared when it starts), but it is counted (`stall_requeues`): once it has been put back `JOB_MAX_STALL_REQUEUES` times (default 5) the next stall moves it running → failed (`stalled_too_often`) and ends its queue row, so it is not put back again, and a worker that is stopping pauses the jobs still running after its grace (running → paused, `error_code` `resuming`) and puts their queue rows back, so they resume at restart. Other pauses (cost guard K3, a cancelled run) wait for a person.

**Time limit and queue-row claim (audit 15).** A job that runs longer than its kind's limit (a backstop for a hung job, not a deadline for a slow one: 6 hours for bulk kinds, 1 hour for interactive ones; `JOB_TIME_LIMIT_BULK_SECONDS`, `JOB_TIME_LIMIT_INTERACTIVE_SECONDS`) is stopped and goes through the ordinary failure path (attempts, back-off; steps that finished are kept, so a retry carries on after them); when the attempts are used it ends running -> failed with `error_code` `timed_out`, and the case lock is released. A parked parent of a page-batch run has no queue row and is not counted. A queue row starts a job only when the job is `queued`, or `running` with `requeued_stall` set (a stall or a parent wake), or `paused` with a code that may resume (`service_busy`, `model_unavailable`, `key_service_unreachable`, `resuming`, `busy_processing`); any other row is skipped and ends, so a duplicate row cannot run a finished, failed, cancelled or person-paused job again. Support's resume (`app.support_job_action`) sets `error_code` to `resuming`, as the person's own Try again does. A case holds at most 5 queued or running jobs of one kind (more for a few kinds: `job_kind_actions.max_active`); the next request is refused with 429 `too_many_jobs` and no job is created. Finished queue rows and their events older than 30 days are deleted daily (`QUEUE_RETENTION_DAYS`), and a deleted case's rows with them. No job status is added.

**Try again is bounded and checked by kind (audit 15, BG-04, BG-07).** The person-driven failed -> queued move (`app.requeue_failed_job`, migration 0144) needs the action registered for the job's kind in `app.job_kind_actions` and only moves the four processing kinds (`scan_document`, `process_bundle`, `process_pages`, `reprocess_case`). It is allowed 5 times per job in its life (`app.pipeline_job_retries`); the 6th is refused and the route answers 409 `retry_limit`. Support requeue below is not counted. `POST /process` returns the case's live `process_bundle` job (queued, running with a heartbeat in the last 30 minutes, or paused with `service_busy`, `model_unavailable`, `key_service_unreachable`, `resuming` or `busy_processing`) instead of queueing another; no status is added. When the job screen 07 shows is a failed `compare_copies` or `reconcile_review`, `POST …/process/retry` puts back that job alone: an older failed job it never showed may read pages again and cost money.

Avodeck support may do the two person-driven moves (`POST /v1/support/jobs/{job_id}/resume` and `/requeue`, permissions.md "Avodeck staff"; `app.support_job_action()`, migration 0035): **support resume** hands a paused job back to the queue and the worker makes the paused → running move when it picks it up (refused while the case is on hold, 409 `case_on_hold`; any status but paused is 409 `job_not_paused`); **support requeue** is failed → queued with `attempts` set back to 0 (any status but failed is 409 `job_not_failed`). What the job was (status, error code, attempts) is kept in `job_support_actions`; the job's own `error_code` becomes `resuming` (the hand-back mark the worker's claim accepts, as for the person's Try again; migration 9008), and the original code is kept in `job_support_actions.error_code`.

The person who reads the pages may also hand back a paused **retry of the unread pages** (`retry_unread_pages`) with "Try again" (`POST /v1/cases/{id}/transcript/retry`, action `page.read`; `app.resume_paused_job()`, migration 0133): the job stays `paused` with `error_code = 'resuming'` and its queue row is brought forward (else one is deferred), and the worker makes the paused → running move when it picks it up; a repeat press while it waits changes nothing, and nothing happens while the case is on hold. While the case is over its allowance the server refuses the press (409 `allowance_used_up`; nothing is queued and the job is left as it was), so a direct call cannot queue a run that would only pause again. If the cost guard pauses it again, `error_code` is `cost_guard` again. A handed-back job counts as running for the screen only while its queue row waits for a worker or is held by one (todo or doing): `resuming` with no such row (a hold was placed before the worker picked it up) is not running, so Try again comes back. While the cost guard still holds the case over its allowance (`app.ai_budget`), the summary says so (`retry.allowance_used_up`) and the screen offers no button.

A job left `running` whose queue row has ended (the worker's database connection dropped while it recorded the end) is put right by the worker's sweep (F52, migration 0134): running → failed (`job_error`), then failed → queued with a new queue row while `attempts` is below the maximum; otherwise it stays `failed`. A `queued` job with no queue row waiting or held (a put-back whose commit went through, then was tried again) is given a new queue row with no change of status (migration 0135); one tagged `case_on_hold` is left to the hold.

A bundle read in page batches (`PIPELINE_BATCH_PAGES` above 0, ADR 0038) has one parent job and child jobs of kind `read_page_batch`. While its batches work the parent is `running` with no queue row of its own (it is parked: the orphan sweep skips it and the heal sweep keeps its `updated_at` fresh), the children follow the machine above, and the worker's sweep mirrors them onto the parent, only while the parent has no queue row and only for changes after the run's last reopen: a child `failed` makes the parent `failed` with the child's code, a child `paused` (any code but `resuming`) makes it `paused` with that code, and a resumable pause that has cleared puts it back to `running` without a new attempt. Waking the parent is not a new attempt (it is put back like a stalled job). When a newer bundle job takes over a run, the older parent, if still `running`, goes `paused` (`cancelled`). Other jobs that waited for the bundle are `paused` with `busy_processing` and no queue row until the sweep hands them back (when the case is not busy: no child with a queue row, no running parent, no parent paused with a resumable code; and not held). The mirror moves a `paused` parent to `failed` as `paused -> running -> failed` in one transaction, because only `running -> failed` is allowed. The parent is `done` only after its final steps have run. No job status is added.

Every step is idempotent, so retrying from the start is always safe. Finished steps are recorded in `job_steps` and skipped on retry; a job whose worker stopped sending heartbeats is put back on the queue (F6).

## Pipeline run (`pipeline_runs.state`, page-batch jobs)

```
ocr_waiting ──▶ ocr_ready ──▶ sort_waiting ──▶ sort_ready ──▶ finishing ──▶ done
    (any state but done) ──▶ closed
```

One row per bundle read in page batches, kept by `app.pipeline_complete_batch`, `app.pipeline_enter`, `app.pipeline_finish_run` and `app.pipeline_heal_runs`. A `*_waiting` state (the phase's batches are being read) becomes `*_ready` only when no batch of the phase is open and no older run of the case with a running parent is still open; that single guarded update also queues the parent's next run (a queue row for the existing parent job, priority 20), so it happens once; the sweep re-queues a `*_ready` or `finishing` run whose parent has no queue row, unless the case is on hold (`pipeline_enter` makes the same move without a queue row when the parent finds nothing open). `ocr_ready` becomes `sort_waiting` when the parent plans the extraction batches, `sort_ready` becomes `finishing` when the parent claims the tail, and `finishing` becomes `done` in its own step, `run_done`, whether or not the tail changed the case. A state never goes back. `closed` is set by a newer bundle job's plan only for a run whose parent is paused or failed, or on which a stop was asked after the parent was created or reopened (a healthy run stays open), and the run's batch jobs then do nothing; a failed or paused batch leaves the run in its `*_waiting` state and Try again reopens only the unfinished batches.

## Upload (`uploads.status`)

```
open ──complete──▶ finalizing ──job verifies all parts──▶ complete
  │                    ├──missing part──▶ open (client resends)
  │                    ├──unreadable/hash/size mismatch──▶ failed
  │                    └──expired past expires_at (job dead)──▶ expired
  ├──client cancels──▶ cancelled
  ├──7 days unfinished──▶ expired
  └──stored file does not match the sha256 sent with `complete`──▶ failed
```

Chunks can be sent (and re-sent) only while `open`. `complete` claims the upload as `finalizing` and enqueues a `finalize_upload` worker job that re-reads, decrypts and hashes every part. Success inserts the document and moves to `complete`; a missing part reopens to `open` so the client can resend; an unreadable part, hash or size mismatch moves to `failed`. Completing twice returns the same document or the same 202. A `failed` upload is closed for good (409 `upload_closed`; F43). A case on hold keeps the job queued (it is processing, not exempt like export and deletion); the upload then expires on schedule, with a job that is not running, once past `expires_at`. Once `finalizing`, an upload past `expires_at` with a dead job is not claimed again (409 `upload_closed`). Only a reopen may change `received` or `chunk_sha256`, and only by dropping entries (migration 0125). Cancelled and failed uploads' parts are cleaned by the daily sweep, which sets `cleaned_at` only after Storage deletion succeeds (R8).

Enforced by `app.uploads_guard` (SQLSTATE `AV409`). The daily `expire_uploads` schedule (`core/housekeeping.py`, keyed by date, F28) expires open uploads past `expires_at` and finalizing uploads whose job is done/failed past `expires_at`, deletes their chunks from Storage (paginated), and returns terminal rows needing cleanup. `reconcile_upload_objects` then sweeps the touched cases (and `scripts/reconcile_uploads.py` all cases): an `uploads/{uuid}` folder is deleted only if its row is terminal without a document (then marked cleaned after the delete) or it has no row and every object is older than 8 days; anything else is left.

## Finding (`findings.decision`)

null → relevant / not_relevant / explained_elsewhere (reason required for the last two). The expert can change a decision at any time; every change is audited. A re-run keeps decisions on findings that still exist.

Status (`findings.status`): open → gone when a re-run of the same check no longer finds it; gone → open if a later run finds it again (its decision is kept). Code never decides or deletes a finding. A `gone` finding the expert has decided stays listed on screen 13, marked "no longer found"; an undecided `gone` finding is hidden. One finding per check and set of evidence facts (`findings_one_each`).

## Comment (`comments.resolved_at`)

open → resolved (any case reader); resolved → open (any case reader). Only the author changes the words; every change is audited. Comments never appear in a report.

## Expert meeting (`expert_meetings.status`)

draft → out_for_signature (step-up) → signed (e-sign webhook). draft → signed_external when a document signed outside Avodeck is uploaded (hash stored). out_for_signature → draft if a participant declines or the agenda changes (new agenda version). Signed and signed_external are immutable.

## Offline package

built → downloaded (once) → expired (at `expires_at`) or revoked. Expired and revoked are terminal.

## Deletion

A case in `deleted` is terminal. The certificate row is the only remaining record (no patient data).

## Assumption (`assumptions.status`)

suggested → confirmed / edited (expert, screen 06; `text_verbatim` kept) → suggested only if a new instruction version replaces it. Assumptions belong to the question set: they lock and reopen with it.

## Page quarantine (`page_quarantines.status`)

| From → to | Trigger | Guard |
|---|---|---|
| suggested → confirmed | Named expert (S30) | `fact.verify`; sets `pages.quarantined` and sets the page's suggestions aside |
| suggested → dismissed | Named expert | — |
| confirmed → undone | Named expert | Only before purging; restores the suggestions set aside |
| confirmed → purged | Daily `purge_quarantined_pages` (worker) | A logged request lists the page, or the pack's `quarantine_purge_days` have passed |

Rows start `suggested` (worker or a case member with `page.quarantine`). dismissed, undone and purged are terminal; after purging, undo is 409. Any other change is refused by the database. Purging also rejects every fact on the page and blanks its value, fields and box, and once no page of the uploaded document is still in use, the stored file is deleted too (migration 0115).

## Missing item (`missing_items.status`)

| From → to | Trigger | Guard |
|---|---|---|
| open → requested | Request sent (08b) | Linked `instructing_party_requests` row |
| requested → received | Expert links an appended page, or accepts the matcher's suggestion | Page of the case added after the item was listed |
| open/requested → not_available | Expert, reason required | — |
| not_available → open | Expert | Reason cleared |

Items start `open` (the worker, T-07c). `received` is final. `PATCH /cases/{id}/missing-items/{item_id}` (named expert or assistant, `request.draft`) makes only the received, not_available and open changes; `requested` is set only by sending a request (08b). Any other change is 409, and the database refuses it too.

## Fact–question link (`fact_question_links.status`)

suggested → confirmed / rejected (expert); confirmed ↔ rejected (expert, audited). If the fact is later rejected, the link becomes `stale` and the expert is shown it on screen 13. A new instruction version never deletes links; links to removed questions become `stale` (their `question_id` is cleared; the database guard sets `stale`). A `stale` link cannot be confirmed (409 `stale_link`) and never returns to `suggested`. A link whose fact is rejected reads as `stale` on screen 13; its row keeps its status until foundation's `confirmed_links` keeps to checked facts (see `docs/decisions/deferred.md`).

## Point (`points.status`)

suggested → accepted / dismissed (reason) by the expert; either can be changed back. If the underlying fact is rejected or changes version, an accepted point becomes `stale` until reviewed; suggested and dismissed points keep their status, so `stale` always means it was accepted. A point is accepted only while its fact is checked (409 `not_checked`). Sending a checked fact to Points against (`points/from-fact`) accepts an existing suggested, dismissed or stale point.

## Relevant fact (`relevant_facts.status`)

suggested → dismissed (named expert). Final. A suggestion is no longer shown once the draft cites the fact or the fact stops being citable; it is never suggested again for that question.

## Witness claim (`witness_claims.status`)

suggested → confirmed / edited / dismissed (expert). Becomes `stale` if any fact it relies on changes. A new version of the witness statement adds new claims; old claims stay for the record. Once confirmed, edited or dismissed, a claim changes again only after it becomes `stale`.

## Witness comparison (`witness_comparisons.status`)

queued (named expert asks) → done (claims kept, possibly none) / refused (the model's answer failed twice) / waiting_to_be_read (the named expert has not recorded the statement's page as read; nothing was sent to the model, rule 3). Set by the worker only. done and refused are final; waiting_to_be_read is final for that row, and asking again after the page is read queues a new one. Comparing the same statement again adds no claims. The points response shows the latest status per statement, with `not_yet_run` when none was asked.

## Written question (`written_questions.status`)

received → answering (first edit) → answered (expert marks done) → served (answers document served, then locked). Classification can change only before `answered`. A served answer is changed only by a later round or a supplementary report.

## Written question round

open (received; `extracted_at` is set only once at least one question was found, so a document that yields none can be read again) → answered (every question answered) → served (answers served; `report_servings` row) . open → withdrawn if the party withdraws the questions.

## Opposing claim (`opposing_claims.status`)

unchecked → matches / wrong_page / wrong_value / not_on_page / contradicted (worker) → confirmed by the expert. The page a claim cites and its paragraph are read by code from their words and layout, never taken from the model. A claim stays `unchecked` (and counts as needing the expert's attention) when no single page can be read from its words, when the larger model's answer is unusable, or when it says `matches` without page words that, as a whole run, contain the claimed value (the same check as every fact). Code also counts the sentences naming a page (`opposing_reports.claims_expected`); claims the check missed are added to the attention count until the expert has confirmed every claim that was found (`expert_confirmed`); lines that only number a page ("Page 3 of 20") are not counted. The expert can change any result; each change is audited. An `unchecked` claim can be settled only by the named expert giving their own verdict (a status other than `unchecked`); it is then stored as checked by `expert`, never by the model. Confirming an unchecked claim without a verdict is 409 `not_checked`; setting `matches` on a claim with no evidence page of ours is 409 `no_evidence`. `read_first` is not a stored status: the API shows it in place of the result (with no quote of ours or reason) until that viewer has read the evidence page, and confirming then is 409 `read_first` (rule 3).

## Session (`sessions`)
`aal1` (password only) → `aal2` (authenticator code entered) → revoked. Since ADR 0025 a session lives at `aal1` until the first risky action: every ordinary route works, and step-up routes, the support console and support grants answer 403 `mfa_required` (`mfa_enrolled` false: set up the authenticator; true: enter a code). Enrolling and verifying from `aal1` move it to `aal2` with `mfa_verified_at` now; `aal2` with the code more than 10 minutes old answers step-up routes 403 `step_up_required`. A recovery code signs in at `aal1` with the authenticator removed. Revoked is final: signed out, signed out everywhere, idle (30 minutes), too old (12 hours) or password reset. Entering a code again keeps `aal2` and restarts the 10-minute step-up window; the cookie changes each time.

## Search run (`focus_route_runs.status`; decision 0048, flag `focus_filter`)

Written once at the end of a sort, for each search of the focus version, counted without the pages set aside: `ran` (it looked at every entry), `partial` (some entries could not be looked at), `failed` (none could, for example the meaning model did not answer) or `off` (not in the version's searches, or nothing to look for: the pack lists no code, or has no rule, for the case's topics). There is no waiting state: a search with no row has not run. A new sort of the same version replaces the row, so any status may follow any other. `scoring_status` is `ready` when the newest sort job finished and every search the version froze has a row, whatever its status; a failed `score_focus` job is never `ready`, and a failed AI read job is not a failed sort. A sort under way is never `ready`, also when it is a further sort of the same version (a page set aside, for example): the final check and the spot check wait for it. For a screen that only shows the order, the contract says beside the status whether the last finished order of that version still stands (`sorting_again`): true while a further sort of it, or a further AI read, is waiting, running or paused; false for its first sort, until its first AI read has ended, and when the newest sort failed. A version confirmed before searches were recorded has none to wait for; for the final check `obligations_read` it counts as not sorted under these rules (`sort_again_needed`).

A search that looked in an earlier sort of the version keeps what it looked at when it cannot look now, because today's packs no longer describe it (it does not become `off`) or the embedding model did not answer (the meaning search does not go back to `failed`; a code or rule search that breaks does, because that is a fault); entries it missed (`missed_entry_ids`), entries added since and entries whose words moved count as not covered. A page set aside or brought back queues a sort, which writes the rows again. `rules_changed` (read, not stored: the run's `pack_versions` against the version's) says the packs of the last sort are not the ones the version froze.

The AI read (`ai_read`), when the version froze it, is first written by the sort itself: the entries still to ask about are not covered, so it starts as `failed` or `partial`, or `ran` when there is nothing to ask about. The sort then queues `read_focus_entries` only when flag `focus_ai_read` is on and an entry is left to ask about. That job brings the row up to date after each batch, and the piles wait while it is queued, running or paused. It ends `ran`, `partial` (some entries have no usable answer) or `failed` (none has); a job that dies leaves the row as its last batch left it and the piles open. With the flag off the sort writes `off`; answers already stored for the version are counted instead.

## AI read of an entry (`focus_ai_reads.status`)

(new) or `not_read` -> `asking` -> `read` or `not_read`; an entry with nothing to ask with (no model) is stored as `not_read` directly. `asking` is an entry a job is asking about: it is stored, and the try counted, before the model is called, so no other job asks about it meanwhile and a job that dies has used the try. It counts as not covered. When that job no longer runs, the next one takes the entry over (`asking` -> `asking`) if a try is left; if none is, it stays, and its page is owed a read. `not_read` is an entry the model gave no answer for. When the model answered about it wrongly twice, or only with an answer cut off, that is final for the version and its page is owed a read. Otherwise (a lost answer, a busy service) the next sort of the same version asks again, until two sorts have asked (`times_asked`); after that it stays `not_read` and not covered for the version and its page is owed a read, because every decision about a page sorts again and each call costs money. The try is given back only when the request cannot have reached the model (the cost limit, no such model in this cell, the key service away, identifiers not stripped); a busy service, a timeout and a refusal keep it. Only the run that made a claim (its `batch_id`) ends it. When a sort queued no read because a running job held the entries, and that job leaves one without an answer and with a try left, the job queues one more read. An entry whose words change starts again. `read` is final for the version. Neither ever lowers an entry.

(new) -> `not_eligible` (`not_eligible_reason` `no_words` or `too_long`): an entry that cannot be asked about, stored with its obligation to be read, final for that entry. `asking` -> `stale`: the page's words changed while the model was asked (the claim's `text_version_id` is no longer current); the answer is kept for the history, raises nothing, the try is given back and another job asks again (`stale` -> `asking`).

## Run of the AI read (computed from `focus_run_events`, never stored)

`running` (no `run_finished` event and a job of the run is queued, running or paused) -> `finished` (every entry's last state is `read`) or `finished_with_unread`; `running` -> `abandoned` (no job of the run can go on and none finished it). An `abandoned` run with the same configuration is continued by the next job, so it can be `running` again; a finished one never is. The last job of a run that may still go on (queued, running or paused) writes `run_finished`; the others write `job_left`.

## Focus spot check (`focus_spot_checks.answered_at`)

open (`answered_at` empty) -> answered (every drawn entry has an answer; `answered_at` set). One draw for each case and focus version, made by the named expert (`focus.spot_check`); asking again shows the same draw. An answer (relevant or not relevant) is never changed or removed, and a draw is never changed; the database refuses both (migration 0231). A draw with no entries to look at is answered at once. A new focus version has a new draw. The draw is refused (409 `not_ready`) while the sort is running, has failed or has a search with no run record (decision 0048).

Its words (`words_applied_at`, migration 0239): collecting (empty) -> applied (set once, when every entry is answered and there is at least one word). While collecting, words are only added. Applying hands them all to the issues at once and makes one new focus version; after that the check takes no more words and cannot be applied again.

## Deferred work (`deferred_work.status`)
Pending → done (delivered), failed (the 8th failed try) or expired (past `expires_at`, never sent). Every move is made by a database function and drops the sealed contents; done, failed and expired are final and the row is deleted a week later. A failed try keeps it pending with the next try after 30 seconds doubling to an hour.

## Email change (`email_changes`)
Waiting → one address confirmed → completed (both confirmed). Waiting or half-confirmed → cancelled (a newer request) or expired (after a day). Completed, cancelled and expired are final.

## Membership (`memberships`)

active (`started_at`) → ended (`ended_at`, by leaving, removal or organisation closure); terminal. Role changes are audited updates on an active membership. Guards: an organisation always keeps at least one owner (the last owner cannot leave or be removed); a person's membership of their personal organisation never ends while the account is open. The running app refuses these with 409 `last_owner` ("Make someone else an owner first.", F32) and 409 `personal_organisation` (`memberships_actor`, migration 1001). Closing a team organisation ends every membership, owners included (migration 1005). Only an owner changes an owner's role or makes someone an owner.

## Invite (`invites`)

pending → accepted (by the invited email, before `expires_at`) / cancelled (owner or admin) / expired (7 days). All three outcomes are terminal; a new invite is a new row. A pending invite whose `expires_at` has passed reads as expired and can no longer be accepted (409 `invite_expired`); an accepted or cancelled one answers 409 `invite_closed`. `invites_guard` (migration 1002) allows only these moves.

## Hearing (`hearings.status`)

scheduled → heard / vacated / adjourned. adjourned sets `replaced_by_hearing_id` to a new scheduled hearing. heard, vacated and adjourned are terminal. Changing a hearing marks its trial packs and offline packages `stale`.

## Deadline (`deadlines`)

open → done (`done_at`, answers served or marked done) / cancelled (`cancelled_at`, set when the case is withdrawn, through `CaseWithdrawn`). Cancelled is terminal and never cleared: it cannot be moved or marked done or undone (409 `cancelled`; `deadlines_guard` refuses any change), and a court direction never picks it up. Done and cancelled deadlines get no reminders. A settled, withdrawn, archived or deleted case gets no new pack deadlines (route and `app.after_serving_pack_deadline`, migration 0702).

## Legal hold (`legal_holds`)

active → released (`released_at`, named expert or org owner, step-up) or → released automatically at `until`. While any hold is active the case cannot move to `deleted`.

## Invoice (`invoices.status`)

draft → sent (immutable from here) → part_paid → paid; sent/part_paid → written_off (step-up). part_paid and paid follow the sums: adding a payment (`invoice_payments`) or a credit note makes the invoice part_paid while something is owed and paid when payments reach the total less credit notes. Corrections are `credit_notes`, never edits. paid and written_off are terminal unless a credit note is issued (which is a new row).

## Court bundle version (`court_bundles`)

received → matching (job) → matched → confirmed (expert confirms the concordance) → superseded (a newer version arrives; `superseded_by_id`). Trial packs use the latest `confirmed` version only.

## Report serving (`report_servings`)

A serving row is created once per recipient and never edited. A mistaken serving is corrected by a new row marked `correction_of` with a reason.

## Support access grant

active (named expert grants, step-up, 24 hours) → expired / revoked. Terminal; every view during the grant is in the audit log. A grant counts only while it was given by the case's current named expert; expiry is checked on every read (`app.case_access`). A new grant on the same case revokes the earlier active one, so a case has at most one active grant (slice O's route). Revoking an expired or revoked grant is 409. Grants, revocations, every view under a grant (`support_access.viewed`) and every look from the support console (`support.case_looked_up`) are in the case's audit trail.

## Custody transfer (`custody_transfers`)

active (support records it for a served case, migration 0032) → revoked (`revoked_at`, by support; final). While active, the custodian (the person named, or the current owners and admins of the organisation named) reads the case and nothing more. A case never served cannot be transferred (409), nor can a closed organisation receive one (409 `organisation_closed`). Refused attempts are audited (`support.custody_transfer_refused`).

## Account created by support (`support_accounts`)

invited (support creates it with a temporary password, migrations 1012, 1013; ADR 0024) → active, when the person has chosen their own password (`people.must_change_password` cleared) and completed MFA in a session. Not stored: read from `people` and `sessions`. While invited, support may make a new temporary password (the old one stops working and the person is signed out everywhere; at most once a minute, else 429 `sent_recently`); once active, 409.

## Case replacement (`case_replacements`)

Created once with its case (`app.create_replacement_case()`, migration 0033), only for a case that has been served; never changes. A served case has at most one replacement that is not deleted: asking again for the same expert and consent returns it, for anything else 409 `replacement_exists` (migration 0034). The new case starts as a draft like any other.

## Trial pack and offline package freshness

current → stale when new material (records, report version, hearing change, court bundle version) arrives after `built_at`. Rebuilding creates a new row; stale packs show a warning and can still be opened.

Each pack and copy stores what it was built from (`built_hearing_version`, `built_last_page_no`, `built_served_version_id`, and the court bundle). It reads as stale when it carries a stored mark (`stale`, set when the court bundle is re-issued) or when that snapshot no longer matches the case (`core/contracts/trial_freshness.py`), with `stale_reason` one of `court_bundle_superseded`, `hearing_adjourned`, `hearing_changed`, `new_served_version`, `new_pages`. Only active copies (built or downloaded) are judged. stale → current never happens: a stale copy is deleted and a new one made.
