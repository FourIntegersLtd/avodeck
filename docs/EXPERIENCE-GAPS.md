# Experience gaps

Checked against commit `68c10465` (main, 21 Dec 2026). Source: two browser passes over the deployed UK
cell on 22 Dec 2026, each finding then traced in the code by read-only sweeps.

How to use: one line per finding. Fix a row test-first, then change its status here. Never re-audit an
area that already has rows; fix the rows.

- Severity: **BLOCKS** (cannot finish a task) · **WRONG** (false message, silent failure, screens disagree) · **ROUGH** (confusing, has a way through).
- Status: `open` · `decided` · `fixed <sha>` · `partly fixed <sha> (<what is left>)` · `closed (<why>)` · `needs-check`.
- Paths: `W/` = `web/src/`, `C/` = `web/src/capabilities/`, `A/` = `api/app/`, `F/` = `api/app/features/`.

## Decisions (22 Dec 2026, founder)

- U-004: keep the "linked to this question" rule; Your opinion also lists checked facts not yet linked, with one click to link.
- U-049: "Send to Points against" asks which question and which side; Points against stays as a screen.
- U-005: the transcript shows ready entries and names the pages still waiting.
- Glossary terms "served", "Points against", "Delivery", "Records custodian" stay.
- Undo a check: allowed for the named expert until the fact is cited or is a point.
- Bulk check: "These are all right" for one set of results on one page, after the page is read; one audit row per fact.
- Redesigns in scope: case details as one form; build, check and sign on one screen; reader toolbar on one row; new case asks only for files and a short name; report typed into the paper; reader panel as three tabs; timeline list view first; Today as one card per case.

## 1. BLOCKS, in fix order

- **U-001** · BLOCKS · fixed `9b108870`, `4d3044da` · Profile "Save your details" answers "Something went wrong"; nothing saves. `C/setup/Profile.tsx:444`, `F/setup/routes_profile.py:48`, `W/foundation/lib/errors.ts:43`
- **U-049** · BLOCKS · fixed `aa5515d0`, `03eb85f7` · A fact sent to Points against shows nowhere: not in Points against, not in Your opinion. `F/reader/router.py:618`, `F/write/routes_points.py:200`, `C/write/Points.tsx:154`
- **U-004** · BLOCKS · fixed `bc96c12a` · Your opinion says "No facts are ready to cite yet" after facts were checked. `F/write/ports.py:115`, `C/write/words.ts:67`, `C/write/Opinion.tsx:529`
- **U-002** · BLOCKS · fixed `009d8170` · The reader leaves a strip about 170 px tall for the page. `C/reader/reader.css:18`, `C/reader/Reader.tsx:803`
- **U-003** · BLOCKS · fixed `bc4a9d07`, `d65c532c` · "Prepare my bundle" with nothing filled in creates an empty case. `C/setup/NewCase.tsx:286`
- **U-005** · BLOCKS · fixed `716125d5` · "Read by transcript" shows no entries while any page is still waiting. `F/reader/transcript_routes.py:76`
- **U-006** · BLOCKS · fixed `069fb4eb`, `d65c532c` · The close screen has no closing button and no reason, for a case not yet ready. `C/close/Close.tsx:480`

## 2. Setup, profile and case details (slice C)

- **U-018** · WRONG · fixed `9b108870` · A role may start in the future. `F/setup/routes_profile.py`, `C/setup/Profile.tsx:758`
- **U-022** · WRONG · fixed `bc4a9d07` · Saving a new case name leaves the old name in the header. `C/setup/NewCase.tsx:884`
- **U-028** · WRONG · fixed `9b108870`, `499cb05a` · "Everything saves as you type." beside a save button; the summary drops profession and number. `W/foundation/i18n/en-GB.json`, `C/setup/Profile.tsx`
- **U-033** · ROUGH · fixed `bc4a9d07` · Empty required fields show the browser's own bubble. `C/setup/NewCase.tsx:923`
- **U-034** · ROUGH · fixed `bc4a9d07` · Case details is five forms with separate save buttons. `C/setup/NewCase.tsx:923`, `C/setup/SubjectIdentity.tsx:72`
- **U-047** · ROUGH · fixed `bc4a9d07` · The letter's due date shows as "2025-12-04" and differs from the saved date with no note. `C/setup/NewCase.tsx:1107`
- **U-050** · WRONG · fixed `4a563d5d`, `dde00ccc`, `cc2f5db9` · "We couldn't read the letter" while case details lists what was found in it; the letter waits behind the bundle. `F/setup/jobs.py:150`, `F/setup/routes_questions.py:165`, `A/core/jobs.py:147`
- **U-059** · WRONG · fixed `dde00ccc`, `d9d11d46` · Issues tab says "You've switched off…" on a new case where nothing was switched. `C/setup/Issues.tsx:26`, `C/setup/Questions.tsx:57`
- **U-060** · WRONG · fixed `dde00ccc` · "You've marked a question as maybe outside your expertise" before the expert touched anything; "Confirm the last 5"; the main button changes sides; "Your wording" under "the letter's own words". `F/setup/routes_questions.py:237`, `C/setup/Questions.tsx:203`
- **U-070** · WRONG · fixed `9b108870` · Profile: "All changes saved" after a failed save; two green buttons; labels differ between add and edit; a role is removed on one click; the balance card overflows; signature instruction twice; no declaration shown. `C/setup/Profile.tsx:137`, `C/setup/setup.css:56`
- **U-072** · ROUGH · fixed `bc4a9d07` · New case: upload status sits below all boxes with no file name; no way to remove a file or an added party; lone star; dark "Dictate". `C/setup/NewCase.tsx:500`, `W/foundation/ui/DropZone.tsx`
- **U-073** · ROUGH · fixed `dde00ccc` · Conflicts: no progress line; "6 questions" where the sixth cannot be pressed; balance text between questions and button; "Step back" is bare text. `C/setup/Conflicts.tsx:117`
- **U-074** · ROUGH · fixed `bc4a9d07` · Case details: date of birth is free text; boxes empty after saving; "Use this / Not this" vanish with no message. `C/setup/SubjectIdentity.tsx:45`, `C/setup/NewCase.tsx:1150`

## 3. Bundle and preparing (slice A)

- **U-015** · WRONG · fixed `97144712` · The "18 of 900 not read" warning leads to a screen that does not mention them. `F/pipeline/router.py:434`, `C/pipeline/BundleReady.tsx:142`
- **U-023** · WRONG · fixed `e088e11b` · "Delivery 1: pages 0 to 0"; "Not given" three times. `C/pipeline/BundleReady.tsx:251`, `C/pipeline/CaseHome.tsx:104`
- **U-024** · WRONG · fixed `7fcb518a`, `99c5ee74` · The private short name goes into the email to the instructing party; "Dear solicitor"; bare "(819)". `F/pipeline/router.py:567`, `packs/jurisdiction/gb-eaw/vocabulary.yaml`
- **U-025** · WRONG · fixed `7fcb518a` · "Need more time?" offers a date a month in the past. `F/pipeline/router.py:587`
- **U-031** · ROUGH · fixed `e088e11b` · The file name wraps one letter per line at 967 px. `C/pipeline/pipeline.css:160`
- **U-053** · WRONG · fixed `e088e11b` · "Add" on the bundle table shows no box to fill. `C/pipeline/BundleReady.tsx:339`
- **U-057** · WRONG · fixed `e088e11b` · Preparing: "0 pages from 2 files" after 39 were counted; a tick while running; bar and number disagree. `C/pipeline/Preparing.tsx:38`, `C/pipeline/icons.tsx:29`
- **U-066** · WRONG · fixed `e088e11b` · The private short name is shown as the patient's name ("It is Mrs A's"). `C/pipeline/NotThisPatient.tsx:36`
- **U-069** · WRONG · partly fixed `ec16758c`, `f6570bcd`, `84590a25` (the letter no longer waits, thin pages are re-asked together, Preparing shows time left; the 25 s a page was not measured: no timing rows locally and the production model limits are unknown, see section 11) · Preparing ran at about 25 seconds a page with no estimate; measure first, production limits unknown. `F/pipeline/service.py:1283`, `A/core/config.py:518`
- **U-080** · ROUGH · fixed `e088e11b` · Bundle ready: "Ask" sits above the list of what is missing; stack labels "10 pages" then a bare "1". `C/pipeline/BundleReady.tsx:226`, `C/pipeline/SourceStack.tsx`

## 4. Reading (slice B)

- **U-021** · WRONG · fixed `0a02631d` · The progress bar's spoken label always ends "You've read every page." `C/reader/words.ts:30`
- **U-029** · WRONG · closed (the count is of stored fact status for that page and is right in code; recheck in the next browser pass) · "2 of 2 checked" straight after marking a page read; needs that page's fact rows. `F/reader/router.py:245`
- **U-035** · ROUGH · partly fixed `0a02631d` (the wording is fixed; the 5 to 10 s delay was not reproduced locally, recheck in the browser) · Find results read "Page 1 of 46" for a result count; the 5 to 10 s delay needs a check. `C/reader/words.ts:58`
- **U-036** · ROUGH · fixed `009d8170` · The notes block covers the facts list in a short panel. `C/reader/reader.css:246`
- **U-037** · ROUGH · fixed `0a02631d` · A page-number error stays on screen through later actions. `C/reader/Reader.tsx:569`
- **U-054** · WRONG · fixed `6cdd2a70` · Stray single letters turned a page upside down and marked a fact checked; keys are dropped while a page loads. `C/reader/Reader.tsx:593`
- **U-067** · WRONG · fixed `1a916bac`, `02ac2467` · A handwritten page read with guesses shown as plain fact; couldn't-read screen says "0 of 0 done… All done", its error sits far from the box, "we didn't send it" unexplained. `F/pipeline/words.py:25`, `C/reader/FactCard.tsx:128`, `C/reader/CouldntRead.tsx:194`
- **U-068** · ROUGH · fixed `700ef9f8`, `d14179b5`, `c8cdae89`, `0a02631d`, `47b9c46d` · Silence after the last page; yellow fill hides handwriting; empty "Clips" heading; no undo of a check; no way to check a set. `C/reader/Reader.tsx:1025`, `C/reader/reader.css:85`, `C/reader/ClipsTray.tsx:52`, `F/reader/schemas.py:155`

## 5. Timeline and things to look at (slice D)

- **U-007** · WRONG · fixed `f7e35425` · "Nothing had arrived in the record by this day" for a patient with records from 1986. `F/understand/as_seen.py:36`, `C/understand/Consultation.tsx:376`
- **U-038** · ROUGH · fixed `2077aa79`, `53dde601` · Fourteen controls above the first timeline entry; entries cut short. `C/understand/Timeline.tsx:173`
- **U-052** · WRONG · fixed `cb054cf6`, `99a177db` · One misread date stretches the ruler from 1186 to 1921. `F/understand/repo.py:203`, `F/understand/overview.py:47`, `C/understand/TimelineRibbon.tsx:46`
- **U-075** · ROUGH · partly fixed `2077aa79`, `53dde601`, `90cbef9a`, `ed7a798b`, `87532731`, `d82c7dbf`, `bb588487` (everything but the 20 s load: one repeated pack read was removed, the delay itself was not reproduced locally, recheck on the deployed cell) · Timeline: 20 s "Loading…" (cause not proven); "on on…"; board first; one row per blood result; "Not linked to a question" on a consultation a question names. `F/understand/routes_timeline.py:81`, `C/understand/Timeline.tsx:47`, `C/understand/storyLayout.ts:40`

## 6. Opinion and points against (slice E)

- **U-011** · WRONG · fixed `99c5ee74`, `928fa6a0` · "## Breach of duty" shown with hash marks, then a build note. `packs/jurisdiction/gb-eaw/legal_tests.md`, `C/write/Opinion.tsx:704`
- **U-027** · WRONG · fixed `67d7eeb0` · A clip shows "In report" and "Add to report" together. `W/foundation/ui/ClipsPanel.tsx:54`
- **U-048** · ROUGH · fixed `928fa6a0`, `99c5ee74` · Checks appear five seconds after typing with no "Checking…"; only "obviously" flagged. `C/write/Opinion.tsx:125`, `packs/case-type/clin-neg-breach/opinion.yaml`
- **U-062** · WRONG · fixed `42f6b3fb`, `cdc5b597` · Three green ticks on an empty box; a typed "(page 1)" is not counted and nothing says why; "Add the page" adds nothing; "Fix it" opens the screen at the top. `F/write/lint_store.py:46`, `C/write/Opinion.tsx:752`, `C/report/FinalCheck.tsx:188`

## 7. Report, final check, sign, invoice (slice F)

- **U-009** · WRONG · fixed `99c5ee74`, `87532731`, `4ebe7fa1` · A check titled "Every item in report.yaml required_contents is addressed"; others read like a test log. `packs/jurisdiction/gb-eaw/final_checks.yaml`, `C/report/FinalCheck.tsx:28`
- **U-013** · WRONG · fixed `184c8cd1` · "Your template could not be used" when no template was uploaded. `F/report/docx_out.py:218`
- **U-014** · WRONG · fixed `4ebe7fa1` · "Your saved signature will be added" when none is saved. `C/report/SignSend.tsx:187`
- **U-026** · WRONG · fixed `758e337c`, `4ebe7fa1`, `744c0d6a` · "We've checked your report" above "You haven't run the final check yet"; build, check and sign on three screens. `C/report/FinalCheck.tsx:107`
- **U-055** · WRONG · fixed `5eb91363` · Billing save with bad values shows nothing near the button. `C/report/Invoice.tsx:421`
- **U-063** · WRONG · fixed `4ebe7fa1` · "15 of 23" beside "7 things to fix"; one check not run is counted nowhere. `C/report/FinalCheck.tsx:92`, `F/report/checks.py:577`
- **U-064** · WRONG · fixed `758e337c`, `4ebe7fa1` · Sign and send gives no reason for the orange box or the greyed button and does not say who the report goes to. `C/report/SignSend.tsx:104`
- **U-065** · WRONG · fixed `01c5e70c` · "What the court requires" is all unticked while "Declarations" is ticked; writing a section is far from the paper. `F/report/routes_build.py:212`, `C/report/Report.tsx:194`
- **U-077** · ROUGH · fixed `5eb91363`, `bd37dcdd` · Invoice: "Currency (three letters)", ten boxes, billing details asked per case. `C/report/Invoice.tsx:340`

## 8. Court, trial, close (slices G, I, H)

- **U-008** · WRONG · fixed `766d1a5e` · "Your report has been served" above "Your report hasn't been served yet." `C/after-serving/Served.tsx:40`
- **U-010** · WRONG · fixed `58b3922a`, `069fb4eb` · Header shows "close.status.draft" and "Clin neg breach". `C/close/words.ts:14`, `W/foundation/lib/caseFrame.ts:31`
- **U-012** · WRONG · fixed `e0f22492` · "Make the trial pack" does nothing and gives no reason. `F/trial/routes_pack.py:213`, `C/trial/TrialPack.tsx`
- **U-042** · ROUGH · fixed `ba3389d3`, `069fb4eb` · In "Pause deletion" the first choice sits beside "Why?". `W/foundation/ui/styles.css:244`, `C/close/close.css:2`
- **U-056** · WRONG · fixed `d7394663`, `766d1a5e` · Before a report is sent: an experts' discussion is accepted, the supplementary report gives a generic error, "Put on hold" acts on one click. `F/trial/routes_meetings.py:295`, `C/after-serving/Addendum.tsx:16`, `C/after-serving/CourtOrders.tsx:167`
- **U-076** · ROUGH · fixed `d9d11d46`, `766d1a5e` · Ten Court tabs before a report exists; "Add the file first" with no link; capitals and a fourth choice style. `W/foundation/ui/CaseHeader.tsx:63`, `C/after-serving/Questions.tsx:334`

## 9. Shell, Today, account, across screens (foundation, slice O)

- **U-016** · WRONG · fixed `67d7eeb0` · "Change" beside Password sends an email on one click. `C/account/Account.tsx:161`
- **U-017** · WRONG · fixed `693de332`, `3ba4b37d`, `bc4a9d07` · A past due date is accepted and a late report is flagged nowhere. `A/core/routes/cases.py:82`, `A/core/routes/today.py:112`
- **U-019** · WRONG · fixed `4d3044da`, `e088e11b` · Unfinished steps carry a tick; "Carry on" differs between case home and Today. `W/foundation/ui/CaseHeader.tsx:116`, `A/core/routes/cases.py:38`
- **U-020** · WRONG · fixed `dde00ccc`, `4ebe7fa1` · Counts disagree between screens (questions, profile parts, final check, pages). `F/setup/routes_questions.py:217`, `F/report/checks.py:423`
- **U-030** · ROUGH · fixed `67d7eeb0` · Two blank seconds on every full load. `W/app/routes.tsx:14`
- **U-032** · ROUGH · fixed `67d7eeb0` · Today, Cases and Help disappear inside a case. `W/foundation/ui/AppShell.tsx`
- **U-039** · ROUGH · fixed `ab7862ad`, `0d298951` · See U-058.
- **U-040** · ROUGH · fixed `67d7eeb0` · "Where you're signed in" lists raw browser strings. `A/core/auth/session.py:158`, `C/account/Account.tsx:256`
- **U-041** · ROUGH · closed (accessible names exist in code; recheck in the next browser pass) · Icons with no words.
- **U-043** · ROUGH · fixed `bc4a9d07`, `6627d73a`, `5316887b` · Three date styles; mixed typefaces; labels in capitals. `W/foundation/i18n/dates.ts`
- **U-044** · ROUGH · fixed `ba3389d3`, `6627d73a`, `5316887b` · Text under 17 px and links under 52 px. `W/foundation/ui/styles.css:406`
- **U-045** · ROUGH · fixed `67d7eeb0` · Help "Send" greyed with no reason; "Help" not highlighted. `C/today/Help.tsx:46`
- **U-046** · ROUGH · fixed `3ba4b37d` · "See what is due this week" beside "Nothing due this week". `C/today/Today.tsx:148`
- **U-051** · WRONG · fixed `4d3044da` · Step bar reads "Read 0%" until the expert leaves the reader; "Prepare" ticked at "0 of 4". `W/app/CaseLayout.tsx:41`, `W/foundation/ui/CaseHeader.tsx:88`
- **U-058** · WRONG · fixed `ab7862ad`, `0d298951`, `e088e11b`, `766d1a5e`, `35b193b3` · Messages read "Something changed in …", even for "your bundle is ready". `C/account/Messages.tsx:14`
- **U-061** · WRONG · fixed `3ba4b37d` · Your cases: "Where you are" is empty; a search changes the footer and the counts. `A/core/routes/today.py:75`, `C/today/Cases.tsx:131`
- **U-071** · ROUGH · fixed `67d7eeb0`, `35b193b3` · Account: the code is asked before the box is checked; three names for the code; a floating notice; no "Saved" on preferences; team settings for a practice of one. `C/account/Account.tsx:141`, `W/foundation/lib/stepUp.tsx:76`, `C/organisations/OrganisationSettings.tsx:115`
- **U-078** · ROUGH · fixed `693de332`, `3ba4b37d` · Today is a flat list mixing cases; the wrong case under "Pick up where you left off"; a bare number on the bell. `C/today/Today.tsx`, `W/foundation/ui/AppShell.tsx:158`
- **U-079** · ROUGH · partly fixed `ba3389d3`, `ae41c27d` (one pick-one look, the shared bottom bar and red outlines are in; the letter and timeline viewers still use their own page viewer, not the reader's) · Three "pick one" styles; no fixed main button; two page viewers; text links doing a button's job. `W/foundation/ui/SegmentedControl.tsx`, `W/foundation/ui/Choices.tsx`, `W/foundation/ui/PageViewer.tsx`
- **U-081** · ROUGH · fixed `3ba4b37d` · "How a case works" names the last step differently from the case screen; "Close" and "Got it" together. `C/today/HowCaseWorks.tsx:68`

## 10. Copy

Fixed: both passes' copy tables (build text, jargon, vague, machine-sounding), by each owner in its own
`words.ts` and by foundation in `en-GB.json` (`99c5ee74`, `ae41c27d`, `428db929`, `6627d73a`, `e96adfcc`,
`20494fed`). The four glossary terms stay. The key guard now also covers built keys such as
`status.${status}` in seven slices (`67d7eeb0`); reader, pipeline and understand are not yet under it.

## 10b. Found by the reviews of this branch (each caused by the fix named)

- **R-01** · WRONG · fixed `6534f726` · caused by `bc4a9d07` · New case: a second save after the name changed was refused as out of date. `C/setup/NewCase.tsx`
- **R-02** · WRONG · fixed `bd66f4b9` · caused by `700ef9f8` · A check could be undone on a fact cited in a report section, a written answer or a report change. `F/reader/router.py`
- **R-03** · WRONG · fixed `3d2aea9e` · caused by `700ef9f8` · A point could be accepted on a fact whose check had been undone.
- **R-04** · WRONG · fixed `8a74f1f8` · caused by `700ef9f8` · A stale, never-accepted point blocked undoing a check for good.
- **R-05** · WRONG · fixed `e3a621fa` · caused by `aa5515d0` · Sending a fact to Points against was refused when a dismissed point already existed for it.
- **R-06** · WRONG · fixed `744c0d6a` · caused by `758e337c` · "Check my report" could check an old draft after the profile or conflicts changed, and could reuse a waiting check.
- **R-07** · WRONG · fixed `695de848` · caused by `d65c532c` · A case with no readable pages looked finished.
- **R-08** · WRONG · fixed `daf43414` · caused by `700ef9f8` · Undoing a check and citing the fact at the same moment could both succeed.
- **R-09** · ROUGH · closed (jobs are purged before the case; pinned by a test, `5e063382`) · A letter being read while its case is deleted.
- **R-10** · ROUGH · fixed `31ec571d` · caused by `aa5515d0` · Points from a fact answered differently for another case's ids than for made-up ones.
- **R-11** · ROUGH · fixed `64fdce4b`, `cc2f5db9` · Link suggestions ran only from a button; they now run when questions are confirmed and when a fact is checked.
- **R-12** · ROUGH · open · A case opened with no readable pages sends no email, though Preparing says "we'll email you". Needs new message wording (foundation and pipeline).
- **R-13** · ROUGH · open · Quality review leftovers: reader and write each hold a copy of the "which question, which side" picker; two "today" helpers; no shared currency-name helper.
- **R-14** · ROUGH · open · The report build lock covers slice F builds only, not the supplementary report's rows (slice G).
- **R-15** · WRONG · open · already on `main`, not caused by this branch · An organisation owner or admin who is not on the case can get "Something went wrong" downloading a sent invoice: they may record payment but cannot read the case key. The fix widens `case_keys` access, so it needs a decision and a review. `supabase/migrations/0006_foundation_ai_and_keys.sql:52`, `F/report/routes_invoices.py`
- **R-16** · ROUGH · fixed `4e067602` · caused by `ae41c27d` · A new pack vocabulary word changed every recorded letter request in setup's tests; re-recorded.

## 11. Needs a check outside the code

- Why "Mrs A" is still before `active` (job rows and page counts on the deployed cell). Affects U-005, U-006, U-010, U-015, U-019. `F/pipeline/repo.py:1214`
- U-069: production model limits and worker settings, then timing of a 39-page run.
- U-029, U-035 (delay), U-075 (delay).
- Not tested in either pass: sign-in, downloads, dictation, signature upload, a 4,000-page bundle, keyboard-only use, everything after a sent report.

## 12. Left in the live test account (founder to remove by hand)

- Empty case "New case" (`/cases/30e1dbec-…`); case "MA test" (`/cases/32d5f1e6-…`) with a joint statement with "Dr Test Other", a test note, test opinion text and a built report.
- "Mrs A": test opinion text in question 1, page 26 marked read, one letter fact marked correct, a built report.
- One password reset email, which can be ignored.

## Sessions log

| Date | Session | Rows | Commit |
|---|---|---|---|
| 22 Dec 2026 | Rows recorded from both passes | U-001 to U-081 | `68e1cb50` |
| 22 Dec 2026 | Batch 1: profile, new case, case details, reader, opinion, points against | U-001 to U-006, U-018 to U-022, U-028, U-033 to U-037, U-047 to U-051, U-054, U-059, U-060, U-062, U-067, U-068, U-070, U-072 to U-074 | `afa44038`..`53233303` |
| 22 Dec 2026 | Batch 2: report, bundle, timeline, court, trial, close, organisations | U-007 to U-015, U-023 to U-026, U-031, U-052, U-053, U-055 to U-057, U-063 to U-066, U-069, U-075 to U-077, U-080 | `184c8cd1`..`35b193b3` |
| 23 Dec 2026 | Batch 3: Today, account, shared patterns, copy | U-016, U-017, U-027, U-030, U-032, U-039 to U-046, U-058, U-061, U-071, U-078, U-079, U-081, copy | `693de332`..`5316887b` |
| 23 Dec 2026 | Full API run (14,541 passed): two foundation tests brought in line with decisions 0042 and U-003, setup answers re-recorded | R-15, R-16 | `4e067602`, `d6a9e295` |
| 23 Dec 2026 | Correctness review (strongest model) and quality review of the whole range, fixes by each owner | R-01 to R-14 | `31ec571d`..`babbb810` |
