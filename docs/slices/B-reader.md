# Slice B: Reader

Owner: Claude session, branch `slice/b-reader` · Phase: MVP · Migrations 0200–0299

## Goal
The expert reads every page of the bundle themselves. AI suggestions for a page appear only after they have marked it read. They check each suggestion (Correct, Not right, Change a detail) and type out pages the computer couldn't read. The result is the set of **verified facts** every later slice cites, plus a tamper-evident log proving every page was read.

## Screens
- 09 Reading (`S09-Reader`): page image, "Mark as read", suggestions with highlighted words, keyboard navigation, progress
- 10 Pages we couldn't read (`S10-CouldntRead`): queue, expert transcription (typed or dictated), relevance, clearer-copy request, optional second reading
- 09c Reading by what matters (S09c, at `/cases/{id}/read/reading-order?group=`; the old address `read/piles?pile=` leads there; ADR 0039, on for a case only when the staff flag `focus_filter` is on AND the choice saved on the case is on; either off, the reader is as before): the entries in groups (matches, possible, always shown, could not be read reliably, not matched), nothing hidden and page order one tap away, one "I've read this" for each entry, the words that matched marked on the page once it is read, and the spot check of the "not matched" group
- Today cards: registers "pages left to read" and "pages to type out" via `NeedsYouItem`

## Endpoints (architecture 5.2)
- `GET /v1/cases/{id}/pages?cursor=&filter=unread|period|source`
- `GET /v1/cases/{id}/pages/{page_no}`: source, period flag, read state, **no facts**
- `GET /v1/cases/{id}/pages/{page_no}/image?zoom=`: streamed, `Cache-Control: private, no-store` (thumbnails are slice A's)
- `POST /v1/cases/{id}/pages/{page_no}/read` `{dwell_seconds}`
- `GET /v1/cases/{id}/pages/{page_no}/facts`: **423 `blind_read`** until read
- `GET /v1/cases/{id}/pages/{page_no}/words`: the page's words with boxes (null for typed words), for re-citing a changed fact, and `reading` (corrections in place) to prefill the type-out on S10; **423 `blind_read`** until read, `private, no-store`
- `POST /v1/cases/{id}/facts/{fact_id}/verify` `{action: correct|not_right|edit, new_value?, word_ids?, reason?, fields?, event_date?, corrected_words?}` (If-Match; `fields` checked against the pack kind: 422 `invalid_fields`; `corrected_words {word_ids, text}`: the expert's reading of misread cited words, decision 0018; facts carry `cites_correction`)
- `POST` / `DELETE /v1/cases/{id}/facts/{fact_id}/flag-point`: marks a checked fact for screen 14, or takes it back (E reads the flags through `core/contracts/fact_flags.py`)
- `GET /v1/cases/{id}/progress`
- Focused review (ADR 0039, 404 unless `core/contracts/focus.require_focus_on` passes: the flag and the case's choice both on): `GET /v1/cases/{id}/entries?pile=&cursor&limit` (the piles with counts, the confirmed words and, for each entry, the matched word ids, `core`, `core_reason`, `routes`, `locked` and `raises`, never text; while `locked` the word ids and `raises` are empty, rule 3 and decision 0048; `status` scoring or failed lists nothing; while the same version is sorted again (a decision on a copy or on a page set aside; `sorting_again`) the last finished order is still sent, with `updating: true`, sent at no other time, and the entries it did not have as `unsorted`, and S09c says it is being updated; the spot check and `moved` wait for the new sort; `core=true` lists the must-read core in page order with `core_total` and `core_read`; `unticked_for_you`, sent only above 0, counts the words we had ticked for the expert and unticked, so S09c says the order still rests on them until the issues are confirmed again; a group is sent in reading order, must-read entries first, then those a search raised, then the rest; `entry_id=` gives one entry under the same lock; each raise has the pack's `label`; the read that unlocks is the one recorded for this case, not for another on the same bundle), `GET /v1/cases/{id}/entries/next?after=` (`{status, entry}`: the next entry this person has not read, in the same order (`reading_order.py`), with the same lock; no entry means every one is read only when `status` is ready or partial), `GET /v1/cases/{id}/focus/searches` (how each search went, counts only; `nothing` is a search that had nothing to look for, `off` one switched off; `moved`, sent only once every entry is sorted again, counts the entries now in an `earlier` and in a `later` group than under the last version sorted, an entry of the must-read core by its own group as in `counts`, and apart from them those that joined (`core_joined`) or left (`core_left`) the core and those the last sort did not have (`added`, not called moved); an entry no longer there (its page set aside since, or split) is in none of these numbers, a known limit), `POST /v1/cases/{id}/entries/{entry_id}/read` (the page read path, 423 on facts unchanged), `GET` / `POST /v1/cases/{id}/focus/spot-check` (once drawn the view also says `intended_size`, the sample size or the whole pile, and `drawn_size`, what the draw holds; the draw shrinks only when the live pile has nothing else to draw and grows back when entries can be read again), `PUT …/focus/spot-check/answers/{entry_id}` (`focus.spot_check`, named expert), `POST …/focus/spot-check/add-word` (collects the word on the draw, at most 60 characters) and `POST …/focus/spot-check/apply-words` (all of them in one call once every entry is answered: one new version, one sort, one fresh draw; the body `{seen}`, required (422 without), is the `fingerprint` of the `GET /focus` the expert was shown, 409 `focus_changed` when it is no longer that, because the call confirms whatever else waits on the issues; S09c lists what waits above the button, and for 409 `no_issues` leads to the issues to add one first); both 503 `not_available` until the setup slice registers `reader.add_focus_word`, which takes the list of words. The spot check is a hundred entries (`SPOT_CHECK_SAMPLE_SIZE`), read in parts with `?cursor&limit`, and 409 `not_ready` until the sort is ready
- `GET /v1/cases/{id}/pages/{n}` also carries `period_start` / `period_end` (the case's period of interest, read from `cases`), so the S09 banner can say "(Feb 2024 to Aug 2024)"
- `GET /v1/cases/{id}/pages/unreadable` (each page also says `is_copy` and `has_clearer_copy`; `pages/{n}/facts` rows carry `related`: other suggestions on the same page and day, shown as "the record found with it") The facts list also says `reassigned` (true when a fact on the page is suggested again because the named expert changed; screen 09 then explains it, nothing lost).
- `PUT /v1/cases/{id}/pages/{page_no}/transcription` `{text, relevance?}` → 202 job (re-extraction through `core/contracts/pipeline.py` `extract_page_text`, which A implements)
- `GET /v1/cases/{id}/pages/{page_no}/second-reading`: the model's copy (`source: machine_read`, `prompt_version`, `read_at`); by design not behind the blind read (ADR 0030) but needs `page.transcribe`. `POST` queues nothing while a reading for the page is waiting or done (returns the existing job), is limited to 6 a minute, and a refused or failed one may be asked again (audit step 14)
- Facts carry `verified_by` / `verified_at` (latest check, from `fact_verifications`); `verify` as correct is 422 unless the cited words show the value (audit step 14)
- Reading by transcript (S09b, ADR 0028, migration 0215): `GET /v1/cases/{id}/transcript/entries?offset&limit` (`{status, total, entries, picture_pages, unread_pages}`, no facts; `unread_pages` are pages the computer could not read, read by opening the picture; a failed entries job is not re-queued by polling), `POST …/transcript/retry` (202 `{status}`, `page.read`; the reader's own "Try again"), `POST …/transcript/seen` (`{entry_id, dwell_ms}` or `{page_no, picture_opened}` returns `{pages_read}`; the server decides when a page is read, 1.5 s per entry, and logs it in `page_reads` with `via = 'transcript'`), `POST …/transcript/download` (202 `{job_id}`, step-up, job `export_transcript`) and `GET …/transcript/download/{job_id}` (the Word file once). Each entry also carries `unsure`: where the computer was not sure of a printed word (`part` before, lines or after; `line`; `start` and `end` in whole characters), with the threshold of the facts panel (confidence below 0.6 and not typed by the expert since), whether or not a suggestion cites it. Unlike the panel, which stops warning once the fact is checked, the transcript goes on marking the word: a mark that followed a fact's status would show which words are facts (rule 3). The screen marks those words where they stand and says so to a screen reader; an entry's date shows its year. The Word and PDF copies do not carry the marks yet
- One build at a time: a press of Download while the same person's build of the same format on the same case is queued or running returns that job's id (no second build, no second `case.transcript_requested` audit row; presses are serialised per case, person and format by an advisory lock). Another format, another person, or a press after the build is done or failed starts a new one. The screen shows a status panel with the time so far while the file is built.
- Word and PDF copies (ADR 0035, migration 0223, job `export_transcript_pdf`): downloadable before reading; a copy never records a read; sections come from the pack's `transcript.yaml`; a coverage line says what the copy covers; the copy is printed as written (no placeholders; founder decision 2026-11-04) and every word read on its pages is printed once (an entry's `before`/`after` for words outside entries, `picture_words` for pages with no entries; a file that would drop or repeat a word is never built), with the coverage counting the whole bundle
- `PATCH /v1/cases/{id}/pages/{page_no}` `{relevance? (relevant | background | nothing), needs_clearer_copy?}` (setting a page aside as a copy is A's `PATCH …/pages/{page_id}/duplicate`)

## Tables owned
`focus_spot_checks` (one seeded draw of the "not matched" entries for each confirmed focus version and the named expert's answers; ids and answers only; an answer is never changed; a drawn entry that is gone or set aside without an answer is replaced from the pile or dropped, 0234; 0231, purge order 9013), `page_pictures_served` (which person was sent the full-size picture of which page, 0233; thumbnails do not count and a full-size fetch from any screen counts, with focused review on or off; "I've read this" on a group entry needs it: 409 `not_seen`), `page_reads` (append-only, hash-chained; `via` page|transcript|entry), `transcript_views` (append-only; 0215, purge splice 1016), `second_readings` (one per page; T-10 lines sealed; `ocr_model_id` 0230; the fresh OCR reading writes an `ai_calls` row, PV-18; 0216, purge splice 1018), `transcript_files` (append-only SHA-256 of each transcript file as built; the download refuses a changed file, 409 `hash_mismatch`, and sends `X-Content-SHA256`; the file lists the bundle pages set aside and why; job-owned, no case_id; 0229), `fact_verifications` (append-only), `fact_flags` (fact_id, flagged_for: points, at), `word_corrections` (the expert's reading of misread words; page-owned, no case_id; decision 0018, migration 0209), `page_turns` (how a page is turned for reading, display only; page-owned, no case_id; migration 0213), `page_notes` (the person's own bookmarks and private notes; page-owned, no case_id; migration 0214), `page_transcriptions` (every typing of an unreadable page, sealed; page-owned, append-only; migration 0228), `page_changes` (earlier relevance / clearer-copy values; page-owned, append-only; 0228), `fact_flag_history` (a flag taken off, by trigger; fact-owned, append-only; 0228). Migration 0226 holds the provenance rules in the database (`facts_provenance`: cited words are the page's own; a checked fact changes only with a log row); 0227 adds the old and new date and basis to `fact_verifications` (inside the row hash, `expert_entered` basis for a date the expert types).

Writes on contract tables: `facts.status` and `facts.value` / `fields` on edit (the original stays in `fact_verifications.old_value`); `pages.relevance`, `pages.transcribed_by_expert_text`, `pages.needs_clearer_copy`. Reads `pages`, `facts`, `ocr_words` (A).

## Worker job
`process_pages` in **transcription mode** (code owned by A, called through `core/contracts/pipeline.py`):
1. Tokenise the expert's text into `ocr_words` rows with `source = 'expert'`.
2. Run `pii.strip`, then T-07b, then `provenance.check` against those words.
3. Store the new facts as `suggested`.

The expert's text is authoritative. Machine words for that page are kept but no longer used for extraction.

## AI tasks (architecture 6.3)
| Task | Model | Input | Output | Check |
|---|---|---|---|---|
| T-10 Second reading | Sonnet 5 vision, London in-region | Page image with identifier regions masked (boxes from M9 over OCR words) | `{lines[{text, confidence}]}` | Only after the expert has transcribed, or when they press "Ask for a second reading"; shown side by side, never merged into the expert's text |
| T-07b (re-run) | Sonnet 5 | Expert transcription tokens | As slice A | Value-in-span against the expert's words |
| T-DICT | Azure Speech (foundation kit) | Audio | Transcript | Expert edits |

## Contracts
- **In:** `pages`, `facts` (suggested) and `ocr_words` from A. Until A lands, use the stub loader `tests/fixtures/stub_facts.py`, built from `evals/gb-eaw/clin-neg-breach/general-practice/expected/facts.json`.
- **Out:**
  - `core/contracts/facts.py: citable_facts(case_id)` returns verified facts whose page has a `page_reads` row. E, F, G and I may cite only these.
  - The page-read log (F's methodology appendix and H's export): `core/contracts/reading.py` `page_read_log(conn, case_id)` and `verification_counts(conn, case_id)`.
  - Fact flags (E).
  - Reading progress (Today).

## Acceptance tests (write first)
- [x] `GET …/pages/118/facts` returns 423 with code `blind_read` before `POST …/pages/118/read`, and 200 after. `GET …/pages/118` never contains facts.
- [x] A different expert gets 404 on every route above.
- [x] Each read appends one `page_reads` row with `prev_hash` and `hash`. The chain verifies, and altering any row breaks verification. UPDATE and DELETE on `page_reads` fail at database level.
- [x] Marking a page read twice keeps the first read time (`at`) and adds the second dwell to the log. Reads are never removed.
- [x] `verify` with `correct` sets `facts.status = verified` and appends to `fact_verifications`.
- [x] `verify` with `edit` stores old and new values. The new value must still appear in the cited words, or the expert must re-select words; otherwise 422.
- [x] `verify` with `not_right` sets `rejected` and asks for an optional reason. A fact the system withdrew (`withdrawn_reason`) is rejected by nobody: `GET …/facts` leaves it out of the facts, both counts, the highlights and the related facts (WRONG-013).
- [x] `verify` on a fact whose page has not been read returns 423.
- [x] `citable_facts()` excludes suggested, rejected and unread-page facts. A core test calls it from a stub report build.
- [x] Suggestions return their `bbox` and `word_ids`. The screen highlights exactly those words (Playwright screenshot check on page 118).
- [x] Facts on duplicate pages are shown on the original, not twice.
- [x] Unreadable queue lists the planted low-confidence handwriting pages (`expected/unreadable.json`) with a done count.
- [x] Saving a transcription queues re-extraction. Resulting facts cite `source = 'expert'` words and start as `suggested`. The page counts as read.
- [x] T-10 is refused (409) before a transcription exists unless `?on_request=true`. The recorded vision request contains no unmasked identifier region (checked against the M9 boxes).
- [x] T-10 output is never written into `transcribed_by_expert_text`.
- [x] `needs_clearer_copy = true` makes the page appear in slice A's instructing-party request draft.
- [x] Progress returns pages read / total and a time estimate from the expert's own median seconds per page by source (default 20 s before there's history).
- [x] Keyboard: `J`/`K` move page, `R` marks read, `1`/`2`/`3` act on the focused suggestion. All actions are also reachable by 52 px buttons.
- [x] No page text, OCR words or transcription appear in logs, job rows or Sentry events.
- [x] Screens 09 and 10 pass Playwright + axe and match their canvas boards.

## Behaviour rules this slice must build (architecture 10, 5.4)

These came out of the behaviour audit and are in scope. Each bullet is an acceptance test to write first. Permissions come from `docs/spec/permissions.md`; scenarios from `docs/spec/scenarios.md`.

**Test inputs:** synthetic files in `bundles/synthetic-mrs-a/inputs/` (built by `make eval-data`), expected results in `evals/gb-eaw/clin-neg-breach/general-practice/expected/inputs.json` under `rotation`.

**Extra endpoints:** `POST /v1/cases/{id}/pages/{page_id}/rotate` (kept for clients; screen 09 no longer uses it), `PUT /v1/cases/{id}/pages/{page_no}/turn`, `GET …/pages/{page_no}/image?size=small`, `POST /v1/cases/{id}/facts/{fact_id}/move`.

- Clips (decision 0040): `POST /v1/cases/{id}/pages/{page_no}/clips` (`page.read`, 201), `GET …/clips` (`case.view_content`, `?include_removed`), `GET …/clips/{clip_id}/image` (JPEG, `private, no-store`), `PATCH …/clips/{clip_id}` (name only), `DELETE …/clips/{clip_id}` (204, hides it). Cutting is server-side (`features/reader/clips_crop.py`, `make_clip`) and records no read.

**Page viewer (approved 2026-10-23, PR1):**
- [x] Turn left, Turn right, Upside down and Undo turn (keys T, Shift+T, U) turn the page at once; the turn is saved in `page_turns` (display only, nothing is read again); the picture, highlights and word picker turn as one, so they stay over the same words at 90, 180, 270 and after undo
- [x] Fit width, Whole page, zoom buttons, Ctrl and the wheel, pinch, and drag to move about; the view stays as left on every page for the visit (held in memory; no browser storage)
- [x] Go to page, and a page strip of every page with read marks: drawn a screenful at a time (4,000 pages), small pictures only for what is drawn, works from the keyboard
- [x] Make it clearer: brightness and contrast change only how the picture is shown

**Page viewer (approved 2026-10-23, PR2):**
- [x] Find words in the bundle (`POST …/search`): only the words read from the pages, with the expert's corrections; never suggestions or facts, so searching is not reading and the blind read holds; answers page numbers and places, hits marked on the page
- [x] Bundle search keeps the case's opened words in memory (`features/reader/search_cache.py`, scalability PR 10): `READER_SEARCH_CACHE_CASES` (8, least recently used out), `READER_SEARCH_CACHE_TTL_SECONDS` (600), `READER_SEARCH_CACHE_MAX_WORDS` (3,000,000); reopened when pages, the words of a page or the expert's readings change (a cheap version read on every search); `search_cache.clear_case(case_id)` drops a case (PR 15 calls it when a case key is destroyed); keys are case ids only, words are opened in a thread, nothing is logged
- [x] Two pages side by side: the clearer copy, else the next page, or any page number
- [x] Full screen (button, F, Escape); view settings held in memory only
- [x] The person's own bookmarks and private notes (`page_notes`, migration 0214): RLS per person, sealed, not reading, never sent to AI; goes with its page on case deletion (no case_id, so no purge-list entry)

- [x] Only the named expert's `page_reads` unlock citing; an assistant's reads are recorded but don't count (permissions `page.read`)
- [x] Only the named expert can verify facts (403 for anyone else)
- [x] Rotation re-runs OCR, keeps the page number, keeps verified facts and re-maps their boxes or flags "Please check"
- [x] Moving a verified fact to a clearer copy keeps its history and bumps its `version`
- [x] Editing a fact bumps `facts.version`; citations then show "changed since cited" (S8)
- [x] Facts on a duplicate page appear only on the original
- [x] Next and `J` stop at the last page (the next page comes from the page list)
- [x] The fact card offers, by button and key, only what the state machine allows (Change only on suggestions; Correct on a checked fact only when it says "Please check")
- [x] "Change a detail" updates `fields`, `event_date` and the box from the chosen words, and logs the real old and new details
- [x] "Please check" (`recheck`) flags show as "Please check", never as "In Points against"; "Take out" removes only the points flag; checking the fact again removes the recheck flag
- [x] A checked fact can still be changed ("Change a detail", "Set date on timeline"); 409 `served_use_supplementary` when a served report cites it, with a link to the supplementary report; an opinion citing it shows the citation changed since cited
- [x] "Move to the clearer copy" on a fact whose page was replaced: choose the words on the copy (`POST …/facts/{id}/move`); the copy must be read first
- [x] S10 starts the type-out from the page's current reading; Save says why it cannot save yet instead of greying out
- [x] Kinds and details use the pack's words (`kindWord`, `fieldWord`)
- [x] "Change a detail" lets the expert choose the cited words over the page (`GET …/words`, toggles by mouse or keyboard); a "Please check" fact saves only with words chosen (422 `words_needed` otherwise)
- [x] Changed `fields` must be fields of the fact's kind in the case pack, with values of their types (422 `invalid_fields`), under the launch and fixture packs
- [x] A re-read re-maps a checked fact only when its words match under rule 2's normaliser ("1.5 mg" is not "15 mg"); each re-map appends a `remapped` verification row; typed words give no box

## Rules that apply
1, 2, 3, 4, 6, 7, 9 from the root `AGENTS.md`.

## Out of scope
OCR and extraction (A), the timeline and links (D), points against (E), Gmail sending (Phase 2).

## Definition of done
Root checklist, plus: on staging, a test expert reads the synthetic bundle and verifies facts, and the page-read log exports as CSV with a valid hash chain.

## Focused review and check when you cite: reader part (decision 0039; planned, flags `focus_filter` and `verify_at_cite`)

The gate (decision 0039 amendment): every focused-review read in this slice asks `on_for_case` (API: `require_focus_on` on the focus routes) or `useFocusOn(caseId)` (web: reader, match marks, groups screen), never the bare flag. A case switched off behaves as with the flag off: all pages, no groups, no match marks, focus routes 404. The served note (`page_pictures_served`) is the one thing not gated: every page opened is recorded, on or off, so a report built after the case is switched on does not say "I did not open" a page the expert opened (BLOCKS-005; pages opened while off before that fix were never recorded and cannot be recovered). So the web asks for a full-size picture only for a page the person has opened (the reader, a transcript picture, a panel or a dialog), and on "These pages may belong to someone else" (screen 30) only once the page is in view; lists and the page strip use small pictures. The pictures the browser keeps are let go when the person signs out or the session ends. Switching off deletes nothing: reads already recorded, scores, versions and the spot check stay, and switching on again picks up the same version. `verify_at_cite` is a separate flag, unchanged.

Pull requests 2 (reader web) and 6 of the plan. Table owned: `focus_spot_checks` (migrations 0231, 0234 and 0239).
- Endpoints: `GET /v1/cases/{id}/entries?pile=` (counts per pile, matched word ids and the term, no facts, no page text); `POST /v1/cases/{id}/entries/{entry_id}/read` records every page of the entry's span through the existing log (`reader/log.py`), so the 423 gate and its guards are untouched; `GET /v1/cases/{id}/focus/spot-check`; `PATCH /v1/cases/{id}/focus/spot-check/{item_id}` `{marked, add_term?}`.
- Web (screen 09c mock-up `S09c-Piles`): a pile navigator beside `PageStrip.tsx`; matched words highlighted with the word named in a "Why this is here" chip; "Couldn't be read reliably" links to the existing `CouldntRead.tsx` flow; "Show all in page order" is always one tap away. Live updates when re-scoring finishes arrive over the existing SSE channel (no polling). While the sort is under way S09c says when it started, or since when it waits (`sort` of `GET /v1/cases/{id}/process`), never how long is left.
- Reading from a group: opening a row opens its page; the button there reads the entry (409 `not_seen` if the picture was never sent). Entries without a score row for the current version are the `unsorted` group ("Not sorted yet"), status `partial`; the reader computes this itself because the contract has no completeness field. A set-aside page is in no group, no draw and cannot be read by entry (404); `core/contracts/focus.py` `entry_bands` now leaves it out (a one-line contract fix). If the entry was replaced after the sorting (404) the screen reads the page instead, and the button waits for the page picture. The served note is written only while focused review is on for the case and never fails a picture. A word is never put in the address (only `term_id`). The answer to a spot check needs the entry's page read (409 `not_read`); two clashing answers give 409 `conflict`; `offer_add_word` is false until setup registers `reader.add_focus_word`.
- Spot check: a seeded random draw of a hundred from the `none` pile, the must-read core left out; the named expert marks each relevant or not; "relevant" offers to add a word. The words wait on the draw and are applied together at the end (decision 0048). `sample_size` is kept on each draw: empty is the old rule of five, whose draws are neither topped up nor reopened. Tests: `test_reader_focus_spot_check_hundred.py`, `test_reader_focus_reasons_locked.py`, `test_reader_focus_old_draws_db.py`.
- Reading order on the web (decision 0048, `Piles.tsx`): the heading is "Your reading order" and the last group is "No link found by the computer". Each group shows "Must read in full" (the must-read core, with its reason), then "Found by a search", then the rest. Until the page is read only the searches' names and the expert's own words show, and an AI-read raise says only "Suggested for reading"; afterwards the reason and how it was mentioned. The reason's words come from the case pack (`focus_reasons` in the specialty's vocabulary, sent as `label`); only the three the searches add themselves have words here, and a reason with none says "Raised by a search". No score, percentage or "relevant" (`PilesReasons.test.tsx`). The spot check shows twenty at a time (`?from=` in the address), keeps the "Words you found", and uses them in one step when every entry has an answer (`SpotCheck.test.tsx`, `e2e/reader/piles.spec.ts`). "Must read in full" is the first list, with how many of it are read, and opens first when it has any entries; "How the searches went" says one line for each search. A row's address carries its entry, so once the page is read the reader asks for that entry by its id and shows why it is here and marks its words (`Why.tsx`, `PilesCore.test.tsx`); before the read it asks for nothing. From an entry opened here the button after the read, J and the Right arrow go to the next unread entry the server names (`entryLinks.ts`), or back to the check for one opened from the check; Previous page, K and the Left arrow stay in page order, and the list of shortcuts says so. While there is no order the screen says so and offers page order, never that everything is read.
- Going through the reading order (audit rows FR-01 to FR-22): with focused review on, `/read` with no page opens the reading order, whose "Start reading" opens its first unread entry; "Show all in page order" still goes page by page. After an entry is read the main button is "Next entry" (`nextEntry.ts`: must read in full, then each group as listed), not "Next page". The total says each entry is in one group and that those to read in full are listed again on their own. All five searches are listed; one the server leaves out was not part of the sort and says "This search is switched off". The spot check has a button on the reading order. Before a draw the spot-check answer carries no `waiting_words` (the web must not read it).
- Pages left to read (`progress`, `progress_many`, `filter=unread`) leave out every set-aside page (`core/contracts/set_aside.py`): confirmed copies and replaced pages as well as quarantined ones (`test_reader_progress_set_aside.py`).
- Layout of the reading order: the way to the next entry comes first; from 960px the list of groups sits beside the open group (stacked when narrower); "How the searches went" is a disclosure under the groups, open when a search needs seeing or the order is `partial`, `failed` or `idle`; each entry says its page range, and the open group says how many of it are read (only the total while more are waiting) (`PilesLayout.test.tsx`).
- With `verify_at_cite` on: findings show as highlights after the page is read (`FactList.tsx`, `FactCard.tsx`, `Highlights.tsx`); the correct, edit and not-right actions stay but nothing queues or blocks.

## Clips (decision 0040)

- [x] Table `clips` (0235) with purge order (9015); sealed picture under `cases/{case_id}/clips/`; only the name and `removed_at` change.
- [x] Five routes (above), the server-side cut at 300 dpi from the page PDF (else the stored picture), respecting rotation, JPEG q85, long side at most 3600 px.
- [x] Screen 09: the Clip button, the drawing layer in page fractions (drag, or click two corners, 8 handles, arrow nudge, Shift and arrow resize, Escape), the tray (open with the box outlined, rename, remove) and faint boxes on the page. Other screens fetch a clip's picture with `clipImage(caseId, clipId)` in `web/src/capabilities/reader/clips.ts`.
- [x] The cut uses the turn the expert saw (`turn` in the request, stored as `rotation`); an oversize or bomb picture is "nothing to cut from"; one PDFium lock (`app.core.pdf.PDFIUM_LOCK`) for the API process; the image route fails closed (404, F143); the tray refetches on focus and visibility; pictures are let go on leaving the case and on sign-out.
- [x] The clips and the pages-we-couldn't-read list are asked for once per visit to the reader and kept as pages turn; both are asked for again when the window is looked at again, after a change made here, and at the next page if they failed to load (`ReaderPageTurn.test.tsx`).
- [ ] No `clips.changed` server-sent event: the case has no event stream yet.
- [ ] Placing a clip in the report is slice F's.

## UX audit fixes (2026-12-22, decisions 0041 to 0046)

- Undo a check: `POST /cases/{id}/facts/{fact_id}/undo` (named expert, action `undo_check`). Refused once an opinion, report section, written answer, report change, citation, point or Points against flag rests on the fact (migrations 0237, 0238). The log takes the action `undo` (migration 0237).
- Undo "Not right" (QA 25 Dec, BLOCKS-001): the same route gives a rejected fact back the status the check log says it had (suggested, verified or edited; migration 0240). `correct` on a rejected fact is refused, so an undo never checks a fact. `FactOut.can_undo_not_right` says whether the Undo button is shown.
- An undo of "Not right" that gives a fact back as verified or edited also asks "Please check" when the cited words do not show its value (rule 2): the undo checks nothing itself, and a fact asking for a check cannot be cited.
- Facts the old Undo left checked are put back by migration 0241 (log rows with reason `repair_0241`, audit `fact.check_repaired`); a decision the expert made since stays.
- One lock order: every fact action holds the fact's page first (page, then facts, then the audit trail), as a re-read and a page set aside do.
- Checking a fact (verify or check a set) queues slice D's `suggest_links` job when the case has a confirmed question and none is already waiting.
- A date to check (`date_basis = please_check`) says "Please check this date on the page" wherever it is printed: reading order and spot check, fact rows and the other records of the day (suggestions only), transcript entries and their year and month headings, and the Word and PDF transcript. A transcript heading or range never takes such a date as certain. An entry's note goes once every fact that gives it its date (a fact of the case citing the entry's words, with the same date) has been checked: worked out when the entry is read (`record_entries.checked_date_entries`), the stored entry is not rewritten; an entry no fact dates keeps its note. On every screen a checked fact carries no date note. Checking never dates a fact with a birth date or from before the birth: the resolver gives no date and `please_check`, as ingest does, and an undated fact keeps its `please_check` through checking, "Not right" and undo.
- Bulk check: `POST /cases/{id}/pages/{n}/facts/check` (named expert, action `bulk_check`), only after the page is read. A suggestion whose date is `please_check` is never part of a set (409; the screen leaves it out of the button). The card's note about such a date shows only while the fact is still a suggestion.
- Keys that save something are off until switched on under "Keyboard shortcuts"; the setting lasts for the visit.
- The side panel is three tabs: On this page, My notes, My clips. A card says when the computer was not sure of the cited words (`unsure_words`: confidence below 0.6, or a handwritten word that gives a figure or the fact's date, however sure the reading was, BLOCKS-004; for a figure only in a detail, every handwritten word cited; a detail's words that are not cited are not marked). A checked fact keeps the mark in quieter words.

## Progressive readiness (ADR 0050, package P2b; flag `PIPELINE_PROGRESSIVE_READY`)

The reader owns what the expert records about a page's states, in four append-only tables (migration 0244):
`late_fact_acknowledgements`, `fact_resolutions`, `region_dispositions` and `own_eyes_checks`. The report reads
them through `app/core/contracts/page_reviews.py` (`page_reviews`), never the tables.

Endpoints: `GET /v1/cases/{id}/reading-state`, `GET /v1/cases/{id}/pages/{n}/review`,
`POST /v1/cases/{id}/pages/{n}/late-facts/acknowledge` `{result_hash}`,
`POST /v1/cases/{id}/facts/{fact_id}/resolve` `{result_hash, item, choice, field?, word_ids?, other_fact_id?, other_result_version?}`,
`POST /v1/cases/{id}/pages/{n}/regions/{region_id}/disposition` `{result_hash, disposition}` and
`POST /v1/cases/{id}/pages/{n}/own-eyes` `{result_hash, outcome, region_id?, fact_ids?, region_ids?, limitation?}`.

- The result hash covers the page's facts by id and `facts.result_version` (raised by the system, never by the
  expert's own check), so checking a fact does not bring the note back.
- A fact that was acknowledged and whose page the system changed again is refused (409 `new_information`) until
  acknowledged again.
- `keep_other` builds the fact's text and fields from the chosen words, and the new value is checked as a value
  marked right is (below); a checked fact becomes `edited` with its log row.
- A value nobody is changing (marking right, checking a set, the recheck after an undo, flagging after a new
  reading) may be all its cited words joined in page order, even where they are apart on the page. A value the
  expert types must be shown by one unbroken run.
- A part whose words all also show another part cannot be swapped, whichever is answered first. If a word is
  corrected after a reading was kept, so that it can no longer be swapped in, the last answer is refused (409
  `changed`) and that field is asked again.
- Unsorted: pages waiting to be processed, or with an entry the current focus has not scored.
- `same_record` records the answer; neither fact is changed or removed.

Answering two readings: each answer is an event and changes nothing else. With the last one the note is cleared and
every other reading kept goes into the fact in one change, its text and its fields both built from the page's words.
Refused when chosen: `served_use_supplementary`, and `cannot_swap` where the two cannot be made to agree. A checked
fact with another note open refuses the last answer (`other_note_first`). For a possible pair the answer names the
`result_version` of the other fact that was seen (409 `changed` if it moved). `complete` is true only when the case is
`ready`, or was never processed progressively. Until then the screen reloads from the case stream's job progress.
