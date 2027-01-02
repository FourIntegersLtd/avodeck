# Test suite review: findings (Phase 1)

30 December 2026, from `main` at `9b653de5`. No tests or production code were changed.

## The answer

**Little should go.** In the pilot slice (trial), 6 of 302 tests can be deleted and 10 merged. 15 more keep every case but share their setup. The other 271 stay as they are.

- **Pilot saving (estimate):** about 200 of roughly 5,600 test lines, or 3–4%.
- **Other slices (estimate, from 300 sampled tests):** 1–4% of API test lines, about 1,500–5,500. Most would come from shared setup and merging, not deletion.
- **Running time will barely change.** No trial test appears among the slowest in the CI logs read.
- **The larger gain is slowing growth.** The feature skill asks for browser, HTTP, unit and component tests for every feature, whatever the risk. That is Phase 3.

## Measured and estimated

| Measured | Estimated |
|---|---|
| Line and test counts, CI timings, the trial test run and its per-test coverage | Lines saved in the pilot |
| Labels for all 302 trial tests, each read in full (a judgement, not yet tested with faults) | Everything said about savings in other slices |

No faults have been introduced yet, so no deletion here is proven safe. Phase 2 tests that.

## Where the test lines are

Non-blank lines. "Other" is imports, constants and module-level data.

### API by slice

| Slice | Files | Tests | Total | Test bodies | Helpers | Fixtures | Other |
|---|---:|---:|---:|---:|---:|---:|---:|
| foundation | 391 | 2,904 | 46,135 | 29,867 | 5,214 | 2,686 | 8,368 |
| pipeline | 217 | 1,534 | 33,331 | 19,913 | 5,653 | 2,436 | 5,329 |
| reader | 81 | 757 | 15,039 | 10,125 | 1,716 | 1,288 | 1,910 |
| report | 67 | 527 | 14,182 | 8,709 | 2,244 | 1,098 | 2,131 |
| setup | 74 | 472 | 10,563 | 7,027 | 1,254 | 344 | 1,938 |
| write | 41 | 268 | 5,864 | 3,560 | 772 | 522 | 1,010 |
| shared support | 43 | 1 | 5,405 | 3 | 4,044 | 103 | 1,255 |
| after serving | 28 | 164 | 4,720 | 2,885 | 770 | 88 | 977 |
| understand | 33 | 269 | 4,380 | 2,915 | 661 | 58 | 746 |
| trial | 26 | 159 | 3,939 | 2,299 | 707 | 143 | 790 |
| organisations | 31 | 246 | 3,751 | 2,770 | 316 | 63 | 602 |
| close | 5 | 124 | 2,434 | 1,838 | 305 | 80 | 211 |
| **Total** | **1,037** | **7,425** | **149,743** | **91,911** | **23,656** | **8,909** | **25,267** |

The brief had about 137,000 lines and 6,800 tests. This count is higher; the reason was not investigated, so treat the two as different measures.

### API by slice and layer

| Slice | Layer | Files | Tests | Total | Test bodies | Helpers | Fixtures | Other |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| after serving | fixtures | 1 | 0 | 341 | 0 | 205 | 61 | 75 |
| after serving | guards | 1 | 4 | 82 | 38 | 6 | 0 | 38 |
| after serving | http | 14 | 74 | 2,185 | 1,404 | 261 | 3 | 517 |
| after serving | repository | 6 | 24 | 565 | 280 | 104 | 21 | 160 |
| after serving | security | 2 | 52 | 1,455 | 1,103 | 186 | 3 | 163 |
| after serving | unit | 4 | 10 | 92 | 60 | 8 | 0 | 24 |
| close | http | 2 | 51 | 720 | 560 | 79 | 20 | 61 |
| close | repository | 2 | 65 | 1,476 | 1,140 | 178 | 60 | 98 |
| close | security | 1 | 8 | 238 | 138 | 48 | 0 | 52 |
| foundation | guards | 51 | 365 | 5,515 | 3,355 | 755 | 185 | 1,220 |
| foundation | http | 52 | 319 | 5,933 | 4,189 | 312 | 529 | 903 |
| foundation | repository | 107 | 635 | 11,706 | 7,566 | 1,163 | 1,040 | 1,937 |
| foundation | root | 1 | 1 | 220 | 4 | 26 | 133 | 57 |
| foundation | security | 27 | 535 | 11,373 | 7,196 | 1,739 | 505 | 1,933 |
| foundation | unit | 153 | 1,049 | 11,388 | 7,557 | 1,219 | 294 | 2,318 |
| organisations | fixtures | 1 | 0 | 60 | 0 | 22 | 16 | 22 |
| organisations | guards | 1 | 1 | 49 | 13 | 27 | 0 | 9 |
| organisations | http | 21 | 211 | 3,131 | 2,407 | 229 | 47 | 448 |
| organisations | repository | 3 | 14 | 280 | 193 | 25 | 0 | 62 |
| organisations | unit | 5 | 20 | 231 | 157 | 13 | 0 | 61 |
| pipeline | guards | 1 | 2 | 52 | 23 | 6 | 0 | 23 |
| pipeline | http | 11 | 82 | 1,913 | 1,148 | 240 | 254 | 271 |
| pipeline | repository | 125 | 796 | 21,817 | 12,453 | 3,866 | 2,053 | 3,445 |
| pipeline | security | 22 | 125 | 3,170 | 1,929 | 516 | 99 | 626 |
| pipeline | support | 1 | 0 | 91 | 0 | 76 | 0 | 15 |
| pipeline | unit | 57 | 529 | 6,288 | 4,360 | 949 | 30 | 949 |
| reader | guards | 2 | 7 | 88 | 48 | 10 | 7 | 23 |
| reader | http | 37 | 393 | 8,124 | 5,652 | 819 | 719 | 934 |
| reader | repository | 27 | 183 | 3,812 | 2,515 | 367 | 337 | 593 |
| reader | security | 3 | 77 | 1,963 | 1,239 | 284 | 225 | 215 |
| reader | unit | 12 | 97 | 1,052 | 671 | 236 | 0 | 145 |
| report | fixtures | 3 | 0 | 549 | 0 | 462 | 0 | 87 |
| report | guards | 1 | 1 | 29 | 12 | 6 | 0 | 11 |
| report | http | 24 | 291 | 8,475 | 5,854 | 786 | 777 | 1,058 |
| report | repository | 16 | 104 | 2,540 | 1,296 | 453 | 247 | 544 |
| report | security | 2 | 43 | 1,317 | 927 | 189 | 36 | 165 |
| report | support | 1 | 0 | 237 | 0 | 198 | 0 | 39 |
| report | unit | 20 | 88 | 1,035 | 620 | 150 | 38 | 227 |
| setup | fixtures | 1 | 0 | 246 | 0 | 175 | 0 | 71 |
| setup | http | 44 | 313 | 7,314 | 5,052 | 703 | 245 | 1,314 |
| setup | repository | 16 | 60 | 1,137 | 660 | 110 | 92 | 275 |
| setup | security | 1 | 53 | 1,348 | 1,003 | 218 | 4 | 123 |
| setup | unit | 12 | 46 | 518 | 312 | 48 | 3 | 155 |
| shared support | fixtures | 1 | 0 | 155 | 0 | 113 | 0 | 42 |
| shared support | support | 42 | 1 | 5,250 | 3 | 3,931 | 103 | 1,213 |
| trial | fixtures | 2 | 0 | 396 | 0 | 246 | 54 | 96 |
| trial | guards | 1 | 5 | 71 | 39 | 17 | 0 | 15 |
| trial | http | 11 | 80 | 1,944 | 1,228 | 282 | 58 | 376 |
| trial | repository | 3 | 8 | 197 | 105 | 29 | 13 | 50 |
| trial | security | 2 | 46 | 1,012 | 774 | 81 | 7 | 150 |
| trial | unit | 7 | 20 | 319 | 153 | 52 | 11 | 103 |
| understand | http | 15 | 103 | 1,897 | 1,369 | 247 | 14 | 267 |
| understand | repository | 5 | 43 | 938 | 544 | 204 | 37 | 153 |
| understand | security | 1 | 22 | 583 | 380 | 96 | 4 | 103 |
| understand | unit | 12 | 101 | 962 | 622 | 114 | 3 | 223 |
| write | fixtures | 1 | 0 | 107 | 0 | 65 | 0 | 42 |
| write | guards | 2 | 3 | 60 | 19 | 14 | 0 | 27 |
| write | http | 23 | 136 | 3,358 | 1,948 | 407 | 410 | 593 |
| write | repository | 7 | 27 | 662 | 411 | 63 | 54 | 134 |
| write | security | 1 | 49 | 1,212 | 861 | 170 | 58 | 123 |
| write | unit | 7 | 53 | 465 | 321 | 53 | 0 | 91 |

### Web

Tests were counted by pattern, so `each` cases count once. Bodies and helpers were not separated for web.

| Area | Files | Tests | Lines |
|---|---:|---:|---:|
| reader | 67 | 563 | 7,656 |
| setup | 48 | 310 | 5,467 |
| understand | 30 | 235 | 3,189 |
| foundation: design system | 35 | 255 | 2,931 |
| pipeline | 18 | 190 | 2,599 |
| report | 13 | 214 | 2,591 |
| foundation: libraries | 29 | 190 | 2,474 |
| write | 20 | 154 | 2,223 |
| browser tests (all slices) | 28 | 86 | 1,832 |
| trial | 17 | 140 | 1,661 |
| organisations | 14 | 110 | 1,532 |
| after serving | 16 | 130 | 1,464 |
| today | 16 | 71 | 910 |
| account | 12 | 47 | 769 |
| foundation: guards | 15 | 43 | 745 |
| close | 1 | 45 | 608 |
| **All web, including small areas not listed** | **404** | **2,905** | **40,175** |

## Slowest tests

API, from CI runs 51901710206 and 51900701021 (about 9 minutes each). Two figures are the two runs.

| Test | Seconds |
|---|---|
| Search of a 4,000-page bundle, `test_reader_search_cache_routes.py` | 41.7 / 58.8 |
| `test_foundation_rls_set_access.py` | 31.6 / 28.9 |
| `test_random_rows_never_raise…`, `test_pipeline_result_rows.py` | 30.9 / 14.7 |
| Two tests in `test_pipeline_batches_routes.py` | 30.5 and 22.8 |
| Pipeline sandbox "hang" tests | 14–24 |
| Tenant isolation, escalation level 2 | 18.6 / 8.0 |

Web, from CI run 51885061665 (373 files, four shards of 92–119 seconds). The log gives time per file, not per test.

| File | Seconds |
|---|---:|
| `reader/TranscriptRead.test.tsx` (136 tests) | 27.8 |
| `reader/ReaderPageTurn.test.tsx` (26) | 16.8 |
| `setup/Issues.test.tsx` (85) | 15.3 |
| `pipeline/BundleReadyRetryProgress.test.tsx` (16) | 13.6 |
| `reader/ReaderClips.test.tsx` (44) | 13.1 |

Being slow is not a reason to delete a test. None is proposed for that reason.

## Why trial is the pilot

- It is medium-sized: 159 API tests, 140 web tests and 3 browser tests.
- Nobody is working on it: no open pull request or uncommitted trial work was found, and its last feature commit was 25 December.
- The others fit less well. After serving, organisations and close centre on protected areas. Pipeline, reader, setup and report are large and active. Write and understand changed more recently.

Its limit as a pilot: 162 of its 302 tests are protected, so it may show a smaller saving than a less sensitive slice.

The trial API tests all passed on a separate local database: 265 cases from 159 tests, in 67 seconds on four workers with coverage on. The trial web tests were read but not run.

## Totals by label

A test has one label. "Protected" follows the brief's list.

| Label | API | Web and browser | Total |
|---|---:|---:|---:|
| KEEP, protected | 93 | 69 | 162 |
| KEEP, other | 44 | 65 | 109 |
| SHARE SETUP | 15 | 0 | 15 |
| MERGE | 4 | 6 | 10 |
| MOVE DOWN | 0 | 0 | 0 |
| DELETE | 3 | 3 | 6 |
| **Total** | **159** | **143** | **302** |

Some SHARE SETUP tests are also protected. Every case and assertion in them stays.

## Every proposed deletion

All six came with the original feature work of 18–19 October, not with a bug fix. No spec document names any of them.

| # | Delete | Surviving test | Fault the survivor catches | What is lost |
|---|---|---|---|---|
| 1 | `test_old_packs_go_stale_when_the_court_bundle_is_reissued`, `api/tests/http/test_trial_pack.py:155` | `test_a_reissued_court_bundle_marks_the_copy_stale_too_f35`, `api/tests/http/test_trial_freshness.py:187` | Re-issuing the court bundle does not mark the pack out of date, or gives the wrong reason | A second run under the other pack configuration |
| 2 | `test_a_report_change_is_one_paragraph_of_a_served_version`, `api/tests/unit/test_trial_ports.py:33` | `test_a_noted_change_of_position_becomes_a_g_report_change`, `api/tests/http/test_trial_answers_and_changes.py:141` | A field is dropped or renamed, so the change does not reach the served report's record | Nothing found |
| 3 | `test_the_stand_ins_record_nothing_and_find_nothing`, `api/tests/unit/test_trial_ports.py:48` | `test_the_services_reach_g_through_the_contracts_by_default`, `api/tests/http/test_trial_answers_and_changes.py:197` | The app starts with a stand-in instead of the real link | Coverage of 2 lines that no production code uses |
| 4 | "a changed position is marked in its row and its note link opens the editor at the note", `JointStatement.test.tsx:225` | "a position that differs from the served report asks for a note, sent with the item's version", `JointStatement.test.tsx:70` | The changed text is missing, or the link does not reach the note field | The check on the row's colour class |
| 5 | "a pack made before the court bundle changed says it needs rebuilding", `TrialPack.test.tsx:132` | "a pack that needs rebuilding offers to make it again inside the amber notice", `TrialPack.test.tsx:408` | The out-of-date notice is missing | Nothing found: same data, same text, plus the button |
| 6 | "while matching it says so", `TrialPages.test.tsx:109` | "when the matching ends the rows appear on the case stream's word, with no refresh", `TrialPages.test.tsx:115` | The waiting message is missing | Nothing found: it waits for the same message first |

Web files are in `web/src/capabilities/trial/`.

## Merges and shared setup

Every input and assertion is kept.

| Merge | Into |
|---|---|
| `test_each_agenda_item_lists_the_pages…` | `test_agenda_items_are_copied…` |
| `test_a_changed_row_quotes…` | `test_the_planted_changed_position…` |
| `test_the_deadline_chips_carry…` | `test_creating_a_meeting_sets_deadlines…` |
| `test_clean_pages_are_confirmed…` (unit) | `test_every_page_is_matched…` (unit) |
| Agenda notice: "no item is named" and "nothing needs a check" | The first agenda-notice test, as three cases |
| "shows the paragraph of the report" and "not agreed shows its reason" | "each question shows the pages it cites" |
| "each deadline chip reads in the pack's own words" | "each deadline is a chip…", keeping the check that the rule reference is absent |
| "the matched and missing counts are tiles" | "shows the counts, the missing pages and every row" |

Setup to share, moving to `api/tests/fixtures/trial/`:

- The "upload, then re-issue the bundle" steps, repeated in three tests.
- The "report not served" fixture, written twice.
- The agenda PDF, meeting and offline-copy steps in `test_trial_answers_and_changes.py`.
- The database `world` and `run_as` fixtures, written twice. All four tests in the freshness-columns file use them, including two labelled KEEP.
- The two-pack fixture and the expired-MFA constant, each written four times.
- Helpers that tests now import from other test files.

## The 10 calls I am least sure of

| # | Test | My call | Why it is close |
|---|---|---|---|
| 1 | "the prepare button is the screen's one main action" | KEEP | Checks one CSS class, but "one main action per screen" is a written rule |
| 2 | "the table is printed from a plain button and the screen's one main action is the arrow button" | KEEP | Same reason |
| 3 | "says how many pages it is, with Download PDF and the one main action" | KEEP | Part real check, part CSS class |
| 4 | `test_old_packs_go_stale…` (deletion 1) | DELETE | It runs under both pack configurations; the survivor uses only the launch one |
| 5 | "a changed position is marked in its row…" (deletion 4) | DELETE | Nothing would notice if the row lost its colour |
| 6 | `test_the_stand_ins…` (deletion 3) | DELETE | Removing the unused code would be cleaner, but production code is out of scope |
| 7 | Lookup: "before the PIN it says when the copy ends…" and "a wrong PIN says how many tries are left…" | KEEP both | They overlap, but the first came with a fix |
| 8 | `test_the_preview_counts_pages…` and `test_the_built_pack_records_the_pages…` | KEEP both | They overlap, but one checks the preview and the other the built pack |
| 9 | The unit tests for "report must be served first" | KEEP | HTTP tests cover much of this, but these came with fixes |
| 10 | The three meetings merges | MERGE | They join different checks on one path, so a failure would be less specific |

## The other ten slices

This is a **sample**: 30 tests per slice, picked at random, read but not run. The labels are leads, not proposals.

| Slice | KEEP | SHARE SETUP | MERGE | MOVE DOWN | DELETE | Lines saved in the sample |
|---|---:|---:|---:|---:|---:|---:|
| write | 28 | 0 | 0 | 1 | 1 | 39 |
| report | 29 | 0 | 1 | 0 | 0 | 14 |
| foundation | 28 | 1 | 0 | 0 | 1 | 7 |
| pipeline | 26 | 3 | 1 | 0 | 0 | 22 |
| after serving | 27 | 2 | 0 | 1 | 0 | 9 |
| close | 27 | 3 | 0 | 0 | 0 | 9 |
| organisations | 29 | 1 | 0 | 0 | 0 | 3 |
| reader | 28 | 0 | 0 | 0 | 2 | 11 |
| setup | 28 | 2 | 0 | 0 | 0 | 6 |
| understand | 27 | 1 | 0 | 1 | 1 | 29 |
| **Total** | **277** | **13** | **2** | **3** | **5** | **149 of 4,251 (3.5%)** |

**Estimate for these slices together:**

- **Deletions:** about 1.7% of tests. With a sample this small, the true rate could be about 0.7–3.8%, or very roughly 50–280 of 7,266 API tests.
- **Lines:** about 1–4% of API test lines. No reliable figure can be given for a single slice from 30 tests.
- **Web:** not sampled outside trial.

## Also noticed

- `NoReportChanges` and `NoWrittenAnswers` in `api/app/features/trial/ports.py` are used by no production code.
- One Today test in the trial meetings file has a weak either/or assertion and a filler `assert`. It is worth tightening.
- Per-test coverage worked with `COVERAGE_CORE=ctrace`. CI sets `sysmon`; that setting was not tried here.
- Coverage was used only to find overlaps. 124 of the 159 trial API tests reach no trial line that is theirs alone, yet almost all check something different. Coverage would have been a poor reason to delete them.
- `scripts/check_red_green.py` carries about 60 hand-kept exceptions, which is evidence for Phase 3.
- CI run 52274932655 on `main` (28 December) failed within 15 seconds. The cause was not looked into.

## What Phase 2 would do

1. Record the baseline, then introduce at least 40 faults in a throwaway worktree, including the code behind all six deletions.
2. Trim in small commits: shared setup, merges, then deletions.
3. Repeat the same faults. If one is no longer caught, restore the test responsible.
4. Run the full suite and checks, have the reviewer look for lost behaviour, and open a pull request without merging it.

## Appendix: every trial test

The behaviour column is the test's own name.

### `api/tests/guards/test_trial_ai_schemas.py`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP (protected) | every task is neutral and says never | A prompt starts asking for a conclusion or opinion |
| KEEP (protected) | t22a copies verbatim text checked against word ids | The agenda task returns words without word ids |
| KEEP (protected) | t22b returns ids only | The linking task returns prose instead of ids |
| KEEP (protected) | t22c returns a fixed status and a short reason | The position check returns a free status or a long reason |
| KEEP (protected) | t24 points at sources only | The note check returns text instead of sources |

### `api/tests/http/test_trial_answers_and_changes.py`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| SHARE SETUP | served answers go into the trial pack round by round s11 | Served answers missing from the pack, or under the wrong round |
| SHARE SETUP | served answers go into the offline copy with their round | Served answers missing from the offline copy |
| SHARE SETUP | a noted change of position becomes a g report change | A noted change never reaches the served-report record, or is recorded twice |
| KEEP | the services reach g through the contracts by default | The app starts with a stand-in instead of the real link to slice G |

### `api/tests/http/test_trial_before_serving.py`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| SHARE SETUP | the trial pack screen is told the report is not served | The screen is told the report is served when it is not |
| KEEP (protected) | the trial pack screen is told the report is served | The screen is told the report is not served when it is |
| SHARE SETUP | a discussion cannot be set up before the report is served | A discussion is allowed before serving |
| SHARE SETUP | a court bundle cannot be added before the report is served | A court bundle is allowed before serving |
| KEEP (protected) | the statement screen is told the report is served | The statement screen gets the wrong served flag |
| KEEP (protected) | the send by caption gives both of the packs periods | The caption drops one of the pack's two periods |

### `api/tests/http/test_trial_concordance.py`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP | every page is matched to its trial number or listed as missing | A missing page is shown as matched, or left out of the list |
| KEEP (protected) | the expert confirms a weaker match and others cannot | Someone else confirms a match, or a stale version is accepted |
| KEEP (protected) | the list exports to csv and pdf with step up | Export works without a recent MFA check, or has wrong rows |
| KEEP | telling the instructing party lists missing page numbers only | The message to the instructing party leaks more than page numbers |
| SHARE SETUP | a reissued bundle supersedes the old one with a new list | A re-issued bundle leaves the old one in force |
| KEEP | pages to confirm show on today | Pages waiting to be confirmed never reach Today |
| SHARE SETUP | rows carry the source type and document date and the bundle says what it replaces | Rows lose the source type or date, or the replaced date is wrong |
| KEEP | the server says the missing count and which rows show first | The missing count or the hidden-row count is wrong |

### `api/tests/http/test_trial_concordance_one_trip.py`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP | storing the matches takes one turn whatever the number of pages | Storing matches goes back to one query per page |
| KEEP | the rows and their order are the matches in page order | Batched storing changes the rows or their order |
| KEEP | a page that already has a row keeps it | A batch overwrites a row that is already there |
| KEEP | a trial page another row holds is still refused and nothing is stored | A clash is ignored and half the rows are stored |

### `api/tests/http/test_trial_freshness.py`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP | packs are bound only to a scheduled hearing of the case | A pack is tied to another case's hearing or a cancelled one |
| KEEP | adjourning the hearing marks the pack and the copy stale s10 | An adjourned hearing leaves the pack looking current |
| KEEP | a moved hearing date marks them stale | A moved hearing date leaves the pack looking current |
| KEEP | new pages in the records mark them stale | New record pages leave the pack looking current |
| KEEP | a newer served version marks them stale | A newer served report leaves the pack looking current |
| KEEP | making them again gives a current pack and copy | A rebuilt pack is still marked out of date |
| SHARE SETUP | a reissued court bundle marks the copy stale too f35 | A re-issued bundle leaves the pack or the copy looking current |

### `api/tests/http/test_trial_identity_stripped.py`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP (protected) | t22 never carries the subject | The patient's identity reaches the model |

### `api/tests/http/test_trial_meetings.py`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP | creating a meeting sets deadlines and wording from the pack | Wrong deadlines or wording on a new meeting |
| KEEP | a type the pack does not list is refused | An unknown meeting type is accepted |
| KEEP | meetings take any number of participants on avodeck or not | A participant without an account is refused |
| KEEP (protected) | only people on the case see a meeting and only the expert edits it | An outsider sees a meeting, or a non-expert edits it |
| KEEP (protected) | agenda items are copied and filled word for word from the served report | A position is not word for word from the served report |
| KEEP (protected) | agenda words the model did not copy exactly are dropped | Words the model altered are stored |
| KEEP | the planted changed position needs a note before the statement is prepared | A statement is prepared with an unexplained change of position |
| KEEP | the prepared statement carries the pack declarations word for word | A declaration is missing or reworded |
| KEEP (protected) | sending for signature needs step up and the webhook signs it | A statement is sent without MFA, or the webhook does not sign it |
| KEEP (protected) | a statement signed elsewhere is recorded with its hash | A statement signed elsewhere is stored without its hash |
| KEEP (protected) | a statement out for signature cannot be recorded as signed elsewhere | A statement out for signature is also recorded as signed elsewhere |
| KEEP | a new agenda version shows differences and moves the statement back to draft | A new agenda leaves an old statement ready to sign |
| KEEP | the statement to sign shows on today with its date | The statement to sign is missing from Today |
| KEEP | the meeting types offered come from the pack | Meeting types stop coming from the pack |
| MERGE | each agenda item lists the pages its served paragraphs cite | The cited pages are missing or wrong on an agenda item |
| MERGE | the deadline chips carry the packs own phrase | The deadline phrase stops coming from the pack |
| MERGE | a changed row quotes what the served report said | The changed row quotes the wrong served text |

### `api/tests/http/test_trial_offline.py`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP (protected) | creating a package needs step up and leaves out images | A copy is made without MFA, or contains page images |
| KEEP (protected) | the package is encrypted and its key is released once | The copy is not encrypted, or its key is released twice |
| KEEP (protected) | a revoked package no longer downloads and the status check says so | A revoked copy still downloads |
| KEEP (protected) | an expired package no longer downloads | An expired copy still downloads |
| KEEP (protected) | the status check says only whether the copy may still be opened | The status check gives away more than it should |
| KEEP | the copy carries the case label and each facts source type with its colour | The copy lacks the case label or the source colours |
| KEEP | the list says which copies are live | A dead copy is listed as live |

### `api/tests/http/test_trial_pack.py`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP | the pack uses trial numbers and marks pages not in the bundle | The pack prints our page numbers, or hides pages not in the bundle |
| KEEP | nothing in the pack is smaller than 14 point | Text in the pack is too small to read in court |
| KEEP (protected) | downloading the pack needs step up | The pack downloads without MFA |
| KEEP | settings keep a version and take known sections only | A stale settings save wins, or an unknown section is accepted |
| DELETE | old packs go stale when the court bundle is reissued | A re-issued bundle leaves the pack looking current |
| SHARE SETUP | a pack needs a served report | A pack is built before the report is served |
| KEEP (protected) | a note sentence found in no served document is flagged | A note sentence with no source is not flagged |
| KEEP | the preview counts pages per section and lists a readiness sheet per question | Section page counts are wrong, or a question has no sheet |
| KEEP | the readiness section is accepted and adds a page per question | The readiness section adds no pages |
| KEEP | each readiness sheet knows its page in the printed pack for the footer | A sheet's footer has the wrong page number |
| KEEP (protected) | the pack prints a sealed value | A sealed value prints as ciphertext or blank |

### `api/tests/http/test_trial_prepared.py`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP | a reply is kept with its date and shows on the question s sheet | A reply is lost, or shown without its date |
| KEEP (protected) | only the named expert writes a reply and the question must exist | Someone other than the expert writes a reply |
| KEEP | the reply prints on the readiness sheet in the pack | The reply is missing from the printed sheet |
| KEEP | an unsourced sentence is kept so the choice about it can be made and remembered | The choice about an unsourced sentence is forgotten |
| KEEP (protected) | the choice about a note is the named expert s and takes known choices only | Someone else makes the choice, or an unknown choice is accepted |
| KEEP | telling about missing pages is remembered on the bundle | The screen forgets that missing pages were reported |
| KEEP | the built pack records the pages each section took and the preview agrees | The preview and the built pack disagree on page counts |

### `api/tests/http/test_trial_sealed_files.py`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP (protected) | the trial pack is stored sealed and downloads as the same pdf | The pack is stored in plain form |
| KEEP (protected) | the agenda is stored sealed and still read | The agenda is stored in plain form, or cannot be read back |
| KEEP (protected) | the prepared statement is stored sealed and sent with its plain hash | The statement is stored in plain form, or sent with the wrong hash |
| KEEP (protected) | a statement signed elsewhere is stored sealed under its plain hash | A signed statement is stored in plain form |
| KEEP (protected) | the court bundle is stored sealed and still matched | The court bundle is stored in plain form |
| KEEP (protected) | reading after the case key is destroyed fails | A file is readable after its key is destroyed |
| KEEP (protected) | older plain files are sealed once and a second run changes nothing | Old plain files are missed, or sealed twice |
| KEEP (protected) | the reseal job runs for one case | The resealing job touches another case |

### `api/tests/repository/test_trial_corrected_words_db.py`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP | our pages text reads as the experts correction | Matching ignores the expert's correction |

### `api/tests/repository/test_trial_freshness_columns.py`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP (protected) | packs and copies keep what they were built from | The build-input columns are missing |
| KEEP (protected) | an offline copy has a stale flag with a short reason | The stale flag or its reason limit is missing |
| SHARE SETUP | only the expert who signs marks a copy stale and it stays stale | A non-expert changes the flag, or a stale copy becomes current |
| SHARE SETUP | whoever marks a pack stale also records when | A pack is marked stale with no time recorded |

### `api/tests/repository/test_trial_tables.py`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| SHARE SETUP | people on the case read and only the expert writes | Row-level security lets the wrong person read or write |
| SHARE SETUP | a signed statement never changes | A signed statement can be changed in the database |
| SHARE SETUP | a built trial pack only goes stale | A built pack can be edited in the database |

### `api/tests/security/test_trial_ai_agenda.py`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP (protected) | a hostile sentence in an agenda reaches only the text of t22a and t22b | Hostile agenda text gets into the instructions |
| KEEP (protected) | a hostile sentence in a drafted position reaches only the text of t22c | Hostile position text gets into the instructions |
| KEEP (protected) | a hostile sentence in a note reaches only the text of t24 | Hostile note text gets into the instructions |
| KEEP (protected) | identifiers are stripped from t22c and t24 requests | Identifiers are left in the requests |
| KEEP (protected) | nothing from another case or the experts pages is sent | Another case's data is sent to the model |
| KEEP (protected) | agenda words cannot forge request lines | Agenda words forge a line of the request |
| KEEP (protected) | an honest copy is stored from the agenda words | An honest copy is rejected |
| KEEP (protected) | references to words that are not in the agenda drop the item | Invented word ids are accepted |
| KEEP (protected) | a run that is not one unbroken stretch of the agenda is not stored | A skipped or reordered run is stored |
| KEEP (protected) | a run that starts or ends mid sentence is not stored | A half sentence is stored as an item |
| KEEP (protected) | the item number is the one printed before its words | The wrong item number is stored |
| KEEP (protected) | an ignorable layout character in an agenda word is kept and stored cleaned | A harmless layout character loses the item |
| KEEP (protected) | a bidi joiner or control character in an agenda word still drops the item | A dangerous control character is stored |
| KEEP (protected) | an item that stops at an earlier sentence is not stored and is flagged unread | A cut-short item is shown as complete |
| KEEP (protected) | an ignorable character in a note sentence is stored cleaned | A harmless character breaks a note sentence |
| KEEP (protected) | an empty or partial copy is not shown as a finished agenda | A partial agenda is shown as finished |
| KEEP (protected) | an answer that breaks the schema stores nothing and the agenda is not marked read | An invalid answer is stored |
| KEEP (protected) | markup in an agenda is stored and returned as plain text | Markup is stored as markup |
| KEEP (protected) | the screens render text never markup | A screen renders text as HTML |
| KEEP (protected) | a steered link answer still shows the served words only | A steered answer changes the words shown |
| KEEP (protected) | an empty link answer leaves the position empty not consistent | An empty answer is shown as consistent |
| KEEP (protected) | prose in a reason is refused and shown as could not check | Prose in a reason is shown |
| KEEP (protected) | an answer naming a source that was not offered is refused | An unknown source is accepted |
| KEEP (protected) | a note sentence is sourced only if it is a whole sentence of that source | Part of a sentence counts as sourced |
| KEEP (protected) | sentences missing from the answer are shown as could not check | A skipped sentence is not shown as unchecked |
| KEEP (protected) | nothing an answer says can trigger an action or write outside its rows | An answer triggers an action or a stray write |
| KEEP (protected) | who may start a model call and what happens to the others | The wrong person starts a paid model call |
| KEEP (protected) | every trial model call carries the case and the cost guard applies | A call is not tied to its case or the cost limit |
| KEEP (protected) | a loop cannot make unbounded model calls or queue unbounded reads | A loop makes unlimited paid calls |
| KEEP (protected) | no hostile text reaches the logs | Case text reaches the logs |
| KEEP (protected) | the four schemas hold no free prose and every string array and number is bounded | A schema gains free prose or an unlimited field |

### `api/tests/security/test_trial_provenance_integrity.py`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP (protected) | pv16a a trial pack whose stored file was replaced is refused | A replaced pack file is served |
| KEEP (protected) | pv16a a good pack download carries the hash people check outside avodeck | The download lacks its hash |
| KEEP (protected) | pv16b an offline package whose stored bytes were replaced is refused and keeps its key | A replaced offline copy is served and uses up its key |
| KEEP (protected) | pv16b the package says which inputs it was built from | The copy does not record what it was built from |
| KEEP (protected) | pv16c two pages cannot be given the same trial page | Two pages share one trial page |
| KEEP (protected) | pv16c control a page may keep its own number and many may have none | The limit wrongly blocks legitimate rows |
| KEEP (protected) | pv16d a changed trial page keeps the earlier match and is audited | A changed match loses its history |
| KEEP (protected) | pv16d the history cannot be changed or removed | History can be edited |
| KEEP (protected) | pv18 reading a court bundle with ocr records the call and its job | Reading a court bundle leaves no call record |
| KEEP (protected) | pv18 reading an agenda with ocr records the call and its job | Reading an agenda leaves no call record |
| KEEP (protected) | pv18 control a trial pack records the job that built it | A pack does not record its job |
| KEEP (protected) | pv16e the csv export names the court bundle it maps and its own hash | The CSV does not name its bundle or hash |
| KEEP (protected) | pv16d the history refuses a change through any login and still goes with its case | Another login can edit history |
| KEEP (protected) | pv16c two pages given one trial page both keep a row and the weaker is missing | A clash loses a row |
| KEEP (protected) | pv18 no region in the cell config is an error not a placeholder | A missing region is silently filled in |

### `api/tests/unit/test_trial_bundle_needs_served.py`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP (protected) | a court bundle cannot be added before the report is served | The file is read before the served check |
| KEEP (protected) | a court bundle cannot be reissued before the report is served | A re-issued file is read before the served check |

### `api/tests/unit/test_trial_concordance_served.py`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP (protected) | the answer says whether the report is served | The served flag is wrong |

### `api/tests/unit/test_trial_matching.py`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP | every page is matched to its trial number or listed as missing | A page is matched to the wrong trial page |
| MERGE | clean pages are confirmed and rescanned pages score lower and wait for the expert | A poor scan is confirmed without the expert |
| KEEP | a page number alone never makes a match | A page number alone counts as a match |
| KEEP | each trial page is used once | One trial page is matched twice |
| KEEP | a large bundle is matched quickly | Matching becomes far too slow on a large bundle |

### `api/tests/unit/test_trial_ports.py`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| DELETE | a report change is one paragraph of a served version | A field of the change record is renamed |
| KEEP | answers come as rounds with their answers version | Answers come out in the wrong order |
| DELETE | the stand ins record nothing and find nothing | None in the product: it exercises stand-ins |

### `api/tests/unit/test_trial_route_shapes.py`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP (protected) | a method the path does not offer is 405 | A wrong method gives a 500 or 404 |
| KEEP (protected) | an unsigned webhook call is 401 with or without a secret | An unsigned webhook is accepted |
| KEEP (protected) | a signed but malformed event is 422 | A malformed event causes a 500 |
| KEEP (protected) | the webhook secret comes from the cell config | The secret is read from outside the cell config |

### `api/tests/unit/test_trial_served_rule.py`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP (protected) | any served version is enough | An older served version stops counting |
| KEEP (protected) | nothing served is refused in the screens own words | The refusal has the wrong wording |
| KEEP (protected) | the trial page numbers answer counts any served version | The answer ignores earlier served versions |

### `api/tests/unit/test_trial_services_wiring.py`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP | the cell keys give the live kit and ocr | Live keys do not switch on the live services |
| KEEP | without keys or recordings the model is unavailable | Missing keys crash instead of saying unavailable |

### `web/src/capabilities/trial/JointStatement.busy.test.tsx`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP (protected) | adding the agenda shows it is sending and takes no second file | A second agenda is sent while the first uploads |
| KEEP (protected) | adding a signed copy shows it is sending and takes no second file | A second signed copy is sent |
| KEEP (protected) | saving a position goes busy and sends once | A position is saved twice |
| KEEP (protected) | adding another expert goes busy and sends once | An expert is added twice |
| KEEP (protected) | downloading the statement for signing goes busy and sends once | The statement is requested twice |

### `web/src/capabilities/trial/JointStatement.caption.test.tsx`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP | the send-by date carries the server's caption for both periods | The caption ignores what the server sent |

### `web/src/capabilities/trial/JointStatement.notServed.test.tsx`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP (protected) | before serving, says why, links to the report and offers no form | The form is offered before serving |

### `web/src/capabilities/trial/JointStatement.positions.test.tsx`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP (protected) | once served, says the positions come from the served report | The source of the positions is not stated once served |
| KEEP (protected) | before serving, never says so and asks for the report first | The source is claimed before serving |
| KEEP (protected) | once served, says the positions come from the served report | The served wording is missing in this state |
| KEEP (protected) | with nothing served, says the positions are yours to type in | The expert is not told to type positions |
| KEEP (protected) | served after the agenda was read, the positions left blank are not said to come from the report | Blank positions are said to come from the report |
| KEEP (protected) | a newer served version does not disown positions filled in from the earlier one | Earlier positions are disowned |
| KEEP (protected) | a signed statement with nothing served now asks for nothing to be typed | A signed statement asks for typing |
| KEEP (protected) | once served, promises each question with your position | The promise to fill in positions is missing |
| KEEP (protected) | with nothing served, says the positions will be blank and how to have them filled in | The blank-positions warning is missing |
| KEEP (protected) | a changed position with its report withdrawn speaks of the report you served before | A withdrawn report is spoken of as current |
| KEEP (protected) | if the report stops being served while you fill in the form, the screen says so | The screen misses a change made while the form is open |
| KEEP (protected) | while loading, says nothing about where the positions come from | A claim is made before the answer arrives |
| KEEP (protected) | if that fails, offers to try again and says nothing about it | A failed check has no retry, or makes a claim |
| KEEP (protected) | edited after a newer report was served: the date only | An edited position claims the newer report |
| KEEP (protected) | edited after the served report was withdrawn: the date only | An edited position claims a withdrawn report |
| KEEP (protected) | some filled in from the report and one typed in: not all said to come from it | A typed position is said to come from the report |
| KEEP (protected) | says some are blank (served: %s) | Blank positions are not mentioned |
| KEEP (protected) | someone who cannot add the agenda is only told there is none yet (served: %s) | Someone who cannot act is told to act |

### `web/src/capabilities/trial/JointStatement.test.tsx`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP | with no meeting yet, it offers the pack's meeting types and sets one up | A meeting cannot be set up, or has the wrong types |
| KEEP | shows the questions in a table with both positions, the deadlines and the pack's declarations | Positions, deadlines or declarations are missing |
| KEEP | a position that differs from the served report asks for a note, sent with the item's version | The note is sent without a version, or the field is not reached |
| KEEP | a question not agreed takes a reason | The reason for not agreeing is lost |
| KEEP | preparing asks for missing notes, then offers the statement for signing behind the code | A statement is prepared without notes, or without the code |
| KEEP | the agenda is sent as a PDF and the screen waits while it is read | The agenda is sent wrongly |
| KEEP | when the agenda has been read the questions appear on the case stream's word, with no refresh | The questions need a page refresh to appear |
| KEEP (protected) | a signed statement is shown read-only | A signed statement can be edited |
| KEEP | a signed copy made elsewhere is added as a PDF | A signed copy cannot be added |
| KEEP | when the agenda could not be read in full, a notice names the items and says to check the original | An unread item is not named |
| MERGE | when the agenda could not be read in full and no item is named, the notice still says to check the original | The notice disappears when no item is named |
| MERGE | when nothing needs a check, there is no agenda notice | A notice shows when nothing is wrong |
| KEEP | a link back to after serving, who it is with, the agenda version and when it arrived | The version or arrival date is missing |
| KEEP | each deadline is a chip with its date and the pack's words for the rule | A deadline has the wrong date or words |
| KEEP | each question shows the pages it cites as page references | Cited pages are missing from a question |
| DELETE | a changed position is marked in its row and its note link opens the editor at the note | A changed position looks like any other |
| MERGE | each question shows the paragraph of the report it comes from | The paragraph is missing from a question |
| MERGE | a question not agreed shows its reason in the row | The reason is missing from the row |
| KEEP | the pack's declarations are shown ticked and cannot be unticked | A declaration can be unticked |
| KEEP | another expert is added by name and the meeting then lists them | An added expert is not listed |
| KEEP | the prepare button is the screen's one main action | The main button is drawn as a secondary one |
| KEEP | it sits in the case frame: the case bar with the case name as the page's main heading | The screen loses its case bar or main heading |
| MERGE | each deadline chip reads in the pack's own words, not the rule reference | The rule reference shows instead of plain words |

### `web/src/capabilities/trial/Lookup.notServed.test.tsx`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP (protected) | with no copy, says the report has to be served before a copy can be made | The expert is not told a served report is needed |

### `web/src/capabilities/trial/Lookup.test.tsx`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP | finds a page by either number once the PIN is given, read-only | A page is not found by one of its two numbers |
| KEEP (protected) | with no connection it asks nothing and the copy still opens | The copy fails without a connection |
| KEEP | when the network fails the copy is kept and opens | A network failure loses the copy |
| KEEP | when the check cannot say (signed out) the copy is kept | Being signed out wipes the copy |
| KEEP (protected) | a copy the check calls %s is wiped and not shown | A revoked or expired copy stays readable |
| KEEP (protected) | a wrong PIN says how many tries are left; the fifth wipes the copy | PIN guesses are unlimited |
| KEEP | a page not in the court bundle says so | A page not in the bundle is not marked |
| KEEP | nothing found says so plainly | An empty result shows nothing |
| KEEP | with no copy on this device it says how to get one | A blank screen when there is no copy |
| KEEP (protected) | an out-of-date copy is wiped and not shown | An out-of-date copy opens |
| KEEP (protected) | a copy that has been tampered with does not open | A tampered copy opens |
| KEEP (protected) | the bar has the mark, the title and the read-only chip with its lock, and Exit, with no sign-in or case call | The witness-box screen calls the API |
| KEEP | the words searched for are highlighted in what the record says | Search words are not highlighted |
| KEEP | the bar names the case and each result is coloured by its record source | The wrong case name or source colour shows |
| KEEP (protected) | before the PIN it says when the copy ends and how many tries are left, running down | The end date or the tries left are missing |

### `web/src/capabilities/trial/TrialPack.busy.test.tsx`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP (protected) | saving what goes in goes busy and sends once | Settings are saved twice |
| KEEP (protected) | downloading the pack goes busy and sends once | The pack is requested twice |
| KEEP (protected) | checking a new note goes busy and sends once | A paid note check runs twice |
| KEEP (protected) | making the pack goes busy at once and sends once | Two packs are built |

### `web/src/capabilities/trial/TrialPack.notServed.test.tsx`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP (protected) | before serving, says to serve first, links to the report and offers no pack, note check or copy | A pack is offered before serving |
| KEEP (protected) | once served, offers to make the pack | No pack is offered after serving |

### `web/src/capabilities/trial/TrialPack.test.tsx`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP | shows what goes in, ticked from the settings, and the pack that is ready | Saved choices are not shown |
| KEEP | saving what goes in sends the sections with the settings' version | Settings are sent without a version |
| KEEP | making the pack waits for the job, then shows the new pack | The new pack does not appear |
| KEEP (protected) | a build still running when the time is up says it is slow, keeps waiting, and does not invite a second one | A slow build invites a second one |
| KEEP (protected) | a cancelled build says it failed and lets the pack be made again | A cancelled build waits for ever |
| KEEP (protected) | a pack finished while the page was not listening is found with one question | A finished pack is missed |
| DELETE | a pack made before the court bundle changed says it needs rebuilding | An out-of-date pack shows no warning |
| KEEP | a pack made before %s says why it needs rebuilding | The reason for rebuilding is missing |
| KEEP | a copy for the witness box made before something changed says to make it again, and why | An out-of-date copy shows no warning |
| KEEP | a current copy shows no warning | A current copy shows a false warning |
| KEEP (protected) | a case not yet served cannot have a pack | A pack is offered before serving |
| KEEP (protected) | downloading the pack asks for the code when it is needed | The code is not asked for |
| KEEP | downloading the pack saves the PDF | The PDF is not saved |
| KEEP | checking a new note says which sentences come from what was served | Sources are shown wrongly for a note |
| KEEP | the pack says when it was built | The build time is missing |
| KEEP | a reply is written under a question's sheet and saved with the question number | A reply is saved to the wrong question |
| KEEP | a reply already written is shown in the sheet with its date | A saved reply is not shown |
| KEEP | a sentence found in nothing served can be told to the instructing party or left out, and the choice is kept | The choice about a sentence is lost |
| KEEP (protected) | a copy for the witness box is made, put on this device sealed, and can be opened there | A copy is stored unsealed, or does not open |
| KEEP (protected) | removing the copy asks the server and forgets it on this device | Removing a copy leaves it on the device |
| KEEP | a link back to the trial page numbers | The way back is missing |
| KEEP | each part says how many pages it would add, and readiness sheets can be ticked | Page counts are missing, or a sheet cannot be ticked |
| KEEP | the preview shows one readiness sheet at a time and steps between them | The preview does not step between sheets |
| KEEP | with no readiness sheets there is no preview to step through | An empty preview shows controls |
| KEEP (protected) | printing the pack fetches the PDF behind the code | Printing skips the code |
| KEEP | it sits in the case frame: the case bar with the case name as the page's main heading | The screen loses its case bar or main heading |
| KEEP | the sheet's head shows the trial number beside your page, and its table has the point and the reply | The trial number is missing from the sheet |
| KEEP | says how many pages it is, with Download PDF and the one main action, Print trial pack | The page count is wrong, or the main button is unclear |
| KEEP | a pack that needs rebuilding offers to make it again inside the amber notice | Rebuild is missing from the warning |
| KEEP | a readiness sheet ends with the case, the pack and its page in the printed pack | The sheet's footer has the wrong page |
| KEEP (protected) | a copy waiting to be put on a device says one download is left and when it ends | The download left or the end date is missing |
| KEEP (protected) | a copy already put on a device says no downloads are left | A used copy says it can be downloaded |
| KEEP (protected) | a 410 %s says which case it is and that a new copy made online fixes it | The wrong reason is given for a dead copy |

### `web/src/capabilities/trial/TrialPages.busy.test.tsx`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP (protected) | adding the court bundle shows it is sending and takes no second file | A second bundle is sent |
| KEEP (protected) | telling the instructing party goes busy and sends once | The instructing party is told twice |
| KEEP (protected) | confirming a match goes busy and sends once | A match is confirmed twice |
| KEEP (protected) | downloading the table as a PDF goes busy and sends once | The PDF is requested twice |
| KEEP (protected) | downloading the table as a spreadsheet shows it is working and sends once | The spreadsheet is requested twice |

### `web/src/capabilities/trial/TrialPages.notServed.test.tsx`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP (protected) | before serving, says why, links to the report and offers no upload | An upload is offered before serving |

### `web/src/capabilities/trial/TrialPages.test.tsx`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP | with no court bundle yet, it asks for one in the pack's words and sends it | The bundle is not sent, or is named in the wrong words |
| KEEP | shows the counts, the missing pages and every row with both numbers | Counts, missing pages or numbers are wrong |
| KEEP | confirming a match sends the trial page number with the row's version | A match is sent without a version |
| KEEP | telling the instructing party lists the missing pages to send | The missing list is not sent |
| KEEP | pages already told about stay told after a reload, with no button to tell again | The screen asks to tell them again |
| KEEP (protected) | the table downloads as a spreadsheet behind the code | The export skips the code |
| KEEP | printing the table opens the print frame (it does not download the file) | Print downloads the file instead |
| DELETE | while matching it says so | The waiting message is missing |
| KEEP | when the matching ends the rows appear on the case stream's word, with no refresh | The rows need a page refresh to appear |
| KEEP | the bundle card says which version it replaces | The replaced version is not named |
| MERGE | the matched and missing counts are tiles with the number and what it counts | A count is missing from its tile |
| KEEP | a missing page names its document and date, and the paragraphs that cite it | A missing page has no document or citation |
| KEEP | the table shows a few matched rows with the document, the rest behind 'and N more' | The table hides rows without saying so |
| KEEP | the main action takes you on to the trial pack | There is no way on to the pack |
| KEEP | a new version of the bundle is sent as a re-issue of the one already here | A new version is sent as a first bundle |
| KEEP | it sits in the case frame: the case bar with the case name as the page's main heading | The screen loses its case bar or main heading |
| KEEP | the table is printed from a plain button and the screen's one main action is the arrow button | Two buttons compete as the main action |

### `web/src/capabilities/trial/offlineRoute.test.tsx`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP (protected) | has an element and no lazy loader | The offline screen needs the network to load |

### `web/src/capabilities/trial/search.test.ts`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP | nothing typed finds nothing | An empty search lists everything |
| KEEP | a page number finds everything on that page, by your number or the court bundle's | A page number misses entries on that page |
| KEEP | a date is read in the case's date order | A date is read in the wrong order |
| KEEP | a written-out date finds the fact on that day | A written date finds nothing |
| KEEP | words must all appear, in any case | One matching word is enough |

### `web/src/capabilities/trial/witnessBoxStore.test.ts`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP (protected) | the copy is still there after the page is loaded again, and opens with the PIN | The copy is lost on reload |
| KEEP (protected) | the device holds no key that opens the copy: only a key wrapped by the PIN, and a salt | A usable key is kept on the device |
| KEEP (protected) | a wrong PIN does not open the copy, and the tries left are kept on the device | Reloading resets the PIN tries |
| KEEP (protected) | the fifth wrong PIN wipes the copy from the device | The copy survives the fifth wrong PIN |
| KEEP (protected) | a PIN shorter than six numbers is refused before anything is kept | A short PIN is accepted |
| KEEP (protected) | removing the copy deletes it from the device | Removal leaves the copy behind |
| KEEP (protected) | a copy past its end date is wiped from the device when it is looked for | An expired copy stays on the device |

### `web/src/capabilities/trial/words.oneName.test.ts`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP (protected) | no trial string names the discussion a meeting; the pack's words do | The product uses its own word instead of the pack's |

### `web/e2e/trial/trial.spec.ts`

| Label | Behaviour (the test's own name) | Fault it would catch |
|---|---|---|
| KEEP (protected) | the ${screen} screen passes axe, with 52px buttons and 17px body text | A screen is unreadable or not accessible |
| KEEP (protected) | the witness-box screen opens with no API and no sign-in | The witness-box screen needs the API |
| KEEP (protected) | the witness-box search finds entries in the copy on this device, with no call to the API | Search in the real browser calls the API |
