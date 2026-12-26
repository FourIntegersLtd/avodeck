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
- **U-002** · BLOCKS · fixed `009d8170`, `07262b08`, 348aebe9 (the tall header was N-048) · The reader leaves a strip about 170 px tall for the page. `C/reader/reader.css:18`, `C/reader/Reader.tsx:803`
- **U-003** · BLOCKS · fixed `bc4a9d07`, `d65c532c`, `3db711ab` (the empty save was N-012) · "Prepare my bundle" with nothing filled in creates an empty case. `C/setup/NewCase.tsx:286`
- **U-005** · BLOCKS · fixed `716125d5` · "Read by transcript" shows no entries while any page is still waiting. `F/reader/transcript_routes.py:76`
- **U-006** · BLOCKS · fixed `069fb4eb`, `d65c532c` · The close screen has no closing button and no reason, for a case not yet ready. `C/close/Close.tsx:480`

## 2. Setup, profile and case details (slice C)

- **U-018** · WRONG · fixed `9b108870` · A role may start in the future. `F/setup/routes_profile.py`, `C/setup/Profile.tsx:758`
- **U-022** · WRONG · fixed `bc4a9d07` · Saving a new case name leaves the old name in the header. `C/setup/NewCase.tsx:884`
- **U-028** · WRONG · fixed `9b108870`, `499cb05a` · "Everything saves as you type." beside a save button; the summary drops profession and number. `W/foundation/i18n/en-GB.json`, `C/setup/Profile.tsx`
- **U-033** · ROUGH · fixed bc4a9d07, 222398d8 · Empty required fields show the browser's own bubble. `C/setup/NewCase.tsx:923`
- **U-034** · ROUGH · fixed `bc4a9d07` · Case details is five forms with separate save buttons. `C/setup/NewCase.tsx:923`, `C/setup/SubjectIdentity.tsx:72`
- **U-047** · ROUGH · fixed `bc4a9d07` · The letter's due date shows as "2025-12-04" and differs from the saved date with no note. `C/setup/NewCase.tsx:1107`
- **U-050** · WRONG · fixed `30c7771e`; earlier `4a563d5d`, `dde00ccc`, `cc2f5db9` (re-audit 23 Dec: "couldn't pick out your questions" twice while case details was filled from the same letter, see N-004) · "We couldn't read the letter" while case details lists what was found in it; the letter waits behind the bundle. `F/setup/jobs.py:150`, `F/setup/routes_questions.py:165`, `A/core/jobs.py:147`
- **U-059** · WRONG · fixed `dde00ccc`, `d9d11d46` · Issues tab says "You've switched off…" on a new case where nothing was switched. `C/setup/Issues.tsx:26`, `C/setup/Questions.tsx:57`
- **U-060** · WRONG · fixed `42dd38d6`; earlier `dde00ccc` (re-audit 23 Dec: the banner appears after only choosing the kind "Causation"; "Confirm the last one"; the main button changes sides; "Write it in your own words" under "the letter's own words", see N-017) · "You've marked a question as maybe outside your expertise" before the expert touched anything; "Confirm the last 5"; the main button changes sides; "Your wording" under "the letter's own words". `F/setup/routes_questions.py:237`, `C/setup/Questions.tsx:203`
- **U-070** · WRONG · fixed f84313aa (one green button; the balance card not yet seen in a browser) · Profile: "All changes saved" after a failed save; two green buttons; labels differ between add and edit; a role is removed on one click; the balance card overflows; signature instruction twice; no declaration shown. `C/setup/Profile.tsx:137`, `C/setup/setup.css:56`
- **U-072** · ROUGH · fixed `bc4a9d07`, `698d74a6` (removing and editing a party was N-038) · New case: upload status sits below all boxes with no file name; no way to remove a file or an added party; lone star; dark "Dictate". `C/setup/NewCase.tsx:500`, `W/foundation/ui/DropZone.tsx`
- **U-073** · ROUGH · fixed dde00ccc, 0b2a07f4 · Conflicts: no progress line; "6 questions" where the sixth cannot be pressed; balance text between questions and button; "Step back" is bare text. `C/setup/Conflicts.tsx:117`
- **U-074** · ROUGH · fixed bc4a9d07, 0b2a07f4, f84313aa (day, month and year boxes in the pack's order) · Case details: date of birth is free text; boxes empty after saving; "Use this / Not this" vanish with no message. `C/setup/SubjectIdentity.tsx:45`, `C/setup/NewCase.tsx:1150`

## 3. Bundle and preparing (slice A)

- **U-015** · WRONG · fixed `97144712` · The "18 of 900 not read" warning leads to a screen that does not mention them. `F/pipeline/router.py:434`, `C/pipeline/BundleReady.tsx:142`
- **U-023** · WRONG · fixed `e088e11b`, `375b90b6` (case home was N-051) · 1 file · 0 pages", see N-051) · "Delivery 1: pages 0 to 0"; "Not given" three times. `C/pipeline/BundleReady.tsx:251`, `C/pipeline/CaseHome.tsx:104`
- **U-024** · WRONG · fixed `7fcb518a`, `99c5ee74` · The private short name goes into the email to the instructing party; "Dear solicitor"; bare "(819)". `F/pipeline/router.py:567`, `packs/jurisdiction/gb-eaw/vocabulary.yaml`
- **U-025** · WRONG · fixed `7fcb518a` · "Need more time?" offers a date a month in the past. `F/pipeline/router.py:587`
- **U-031** · ROUGH · fixed `e088e11b` · The file name wraps one letter per line at 967 px. `C/pipeline/pipeline.css:160`
- **U-053** · WRONG · fixed `e088e11b` · "Add" on the bundle table shows no box to fill. `C/pipeline/BundleReady.tsx:339`
- **U-057** · WRONG · fixed `e088e11b`, `795ea33b` (the page count was N-020) · Preparing: "0 pages from 2 files" after 39 were counted; a tick while running; bar and number disagree. `C/pipeline/Preparing.tsx:38`, `C/pipeline/icons.tsx:29`
- **U-066** · WRONG · fixed `e088e11b` · The private short name is shown as the patient's name ("It is Mrs A's"). `C/pipeline/NotThisPatient.tsx:36`
- **U-069** · WRONG · needs-check `ec16758c`, `f6570bcd`, `84590a25`, `795ea33b` (estimate wording fixed in N-020; the speed per page can only be timed on the deployed cell) · Preparing ran at about 25 seconds a page with no estimate; measure first, production limits unknown. `F/pipeline/service.py:1283`, `A/core/config.py:518`
- **U-080** · ROUGH · fixed `e088e11b` · Bundle ready: "Ask" sits above the list of what is missing; stack labels "10 pages" then a bare "1". `C/pipeline/BundleReady.tsx:226`, `C/pipeline/SourceStack.tsx`

## 4. Reading (slice B)

- **U-021** · WRONG · fixed `0a02631d` · The progress bar's spoken label always ends "You've read every page." `C/reader/words.ts:30`
- **U-029** · WRONG · closed (the count is of stored fact status for that page and is right in code; recheck in the next browser pass) · "2 of 2 checked" straight after marking a page read; needs that page's fact rows. `F/reader/router.py:245`
- **U-035** · ROUGH · needs-check `0a02631d` (wording fixed; the delay was not reproduced locally) · Find results read "Page 1 of 46" for a result count; the 5 to 10 s delay needs a check. `C/reader/words.ts:58`
- **U-036** · ROUGH · fixed `009d8170` · The notes block covers the facts list in a short panel. `C/reader/reader.css:246`
- **U-037** · ROUGH · fixed `0a02631d` · A page-number error stays on screen through later actions. `C/reader/Reader.tsx:569`
- **U-054** · WRONG · fixed `6cdd2a70` · Stray single letters turned a page upside down and marked a fact checked; keys are dropped while a page loads. `C/reader/Reader.tsx:593`
- **U-067** · WRONG · fixed `1a916bac`, `02ac2467`, `ec586913` (the couldn't-read screen was N-011) · A handwritten page read with guesses shown as plain fact; couldn't-read screen says "0 of 0 done… All done", its error sits far from the box, "we didn't send it" unexplained. `F/pipeline/words.py:25`, `C/reader/FactCard.tsx:128`, `C/reader/CouldntRead.tsx:194`
- **U-068** · ROUGH · fixed `700ef9f8`, `fa27f5c7` ("These are all right" shows only for two or more results with a value and unit on one date, as decided) · Silence after the last page; yellow fill hides handwriting; empty "Clips" heading; no undo of a check; no way to check a set. `C/reader/Reader.tsx:1025`, `C/reader/reader.css:85`, `C/reader/ClipsTray.tsx:52`, `F/reader/schemas.py:155`

## 5. Timeline and things to look at (slice D)

- **U-007** · WRONG · fixed `f7e35425`, `1327af91` · "Nothing had arrived in the record by this day" for a patient with records from 1986. `F/understand/as_seen.py:36`, `C/understand/Consultation.tsx:376`
- **U-038** · ROUGH · fixed 2077aa79, 53dde601, 0a3f9d28 · Fourteen controls above the first timeline entry; entries cut short. `C/understand/Timeline.tsx:173`
- **U-052** · WRONG · fixed `cb054cf6`, `99a177db` · One misread date stretches the ruler from 1186 to 1921. `F/understand/repo.py:203`, `F/understand/overview.py:47`, `C/understand/TimelineRibbon.tsx:46`
- **U-075** · ROUGH · fixed 0a3f9d28 (a day's prescriptions are one row; "Not linked to a question" stays where no link is confirmed: it is true, decided 23 Dec) · Timeline: 20 s "Loading…" (cause not proven); "on on…"; board first; one row per blood result; "Not linked to a question" on a consultation a question names. `F/understand/routes_timeline.py:81`, `C/understand/Timeline.tsx:47`, `C/understand/storyLayout.ts:40`

## 6. Opinion and points against (slice E)

- **U-011** · WRONG · fixed `99c5ee74`, `928fa6a0` · "## Breach of duty" shown with hash marks, then a build note. `packs/jurisdiction/gb-eaw/legal_tests.md`, `C/write/Opinion.tsx:704`
- **U-027** · WRONG · fixed `67d7eeb0` · A clip shows "In report" and "Add to report" together. `W/foundation/ui/ClipsPanel.tsx:54`
- **U-048** · ROUGH · fixed `928fa6a0`, `99c5ee74` · Checks appear five seconds after typing with no "Checking…"; only "obviously" flagged. `C/write/Opinion.tsx:125`, `packs/case-type/clin-neg-breach/opinion.yaml`
- **U-062** · WRONG · fixed 25a0e4e5 · Three green ticks on an empty box; a typed "(page 1)" is not counted and nothing says why; "Add the page" adds nothing; "Fix it" opens the screen at the top. `F/write/lint_store.py:46`, `C/write/Opinion.tsx:752`, `C/report/FinalCheck.tsx:188`

## 7. Report, final check, sign, invoice (slice F)

- **U-009** · WRONG · fixed `99c5ee74`, `87532731`, `4ebe7fa1` · A check titled "Every item in report.yaml required_contents is addressed"; others read like a test log. `packs/jurisdiction/gb-eaw/final_checks.yaml`, `C/report/FinalCheck.tsx:28`
- **U-013** · WRONG · fixed `184c8cd1` · "Your template could not be used" when no template was uploaded. `F/report/docx_out.py:218`
- **U-014** · WRONG · fixed `4ebe7fa1` · "Your saved signature will be added" when none is saved. `C/report/SignSend.tsx:187`
- **U-026** · WRONG · fixed 758e337c, 4ebe7fa1, 744c0d6a, b8544194, 204c7f16 · "We've checked your report" above "You haven't run the final check yet"; build, check and sign on three screens. `C/report/FinalCheck.tsx:107`
- **U-055** · WRONG · fixed `5eb91363` · Billing save with bad values shows nothing near the button. `C/report/Invoice.tsx:421`
- **U-063** · WRONG · fixed `4ebe7fa1` · "15 of 23" beside "7 things to fix"; one check not run is counted nowhere. `C/report/FinalCheck.tsx:92`, `F/report/checks.py:577`
- **U-064** · WRONG · fixed 758e337c, 4ebe7fa1, b8544194 · Sign and send gives no reason for the orange box or the greyed button and does not say who the report goes to. `C/report/SignSend.tsx:104`
- **U-065** · WRONG · fixed 01c5e70c, 549bb053 (five parts are worked out from the report; four stay as the expert's own ticks, see N-039) · "What the court requires" is all unticked while "Declarations" is ticked; writing a section is far from the paper. `F/report/routes_build.py:212`, `C/report/Report.tsx:194`
- **U-077** · ROUGH · fixed 5eb91363, bd37dcdd, 204c7f16 · Invoice: "Currency (three letters)", ten boxes, billing details asked per case. `C/report/Invoice.tsx:340`

## 8. Court, trial, close (slices G, I, H)

- **U-008** · WRONG · fixed `766d1a5e` · "Your report has been served" above "Your report hasn't been served yet." `C/after-serving/Served.tsx:40`
- **U-010** · WRONG · fixed `58b3922a`, `069fb4eb` · Header shows "close.status.draft" and "Clin neg breach". `C/close/words.ts:14`, `W/foundation/lib/caseFrame.ts:31`
- **U-012** · WRONG · fixed `e0f22492` · "Make the trial pack" does nothing and gives no reason. `F/trial/routes_pack.py:213`, `C/trial/TrialPack.tsx`
- **U-042** · ROUGH · fixed `ba3389d3`, `069fb4eb` · In "Pause deletion" the first choice sits beside "Why?". `W/foundation/ui/styles.css:244`, `C/close/close.css:2`
- **U-056** · WRONG · fixed d7394663, 766d1a5e, e5692130 (the discussion was already refused before serving; confirmed 23 Dec) · Before a report is sent: an experts' discussion is accepted, the supplementary report gives a generic error, "Put on hold" acts on one click. `F/trial/routes_meetings.py:295`, `C/after-serving/Addendum.tsx:16`, `C/after-serving/CourtOrders.tsx:167`
- **U-076** · ROUGH · fixed `d9d11d46`, `766d1a5e`, 8225dc20 · Ten Court tabs before a report exists; "Add the file first" with no link; capitals and a fourth choice style. `W/foundation/ui/CaseHeader.tsx:63`, `C/after-serving/Questions.tsx:334`

## 9. Shell, Today, account, across screens (foundation, slice O)

- **U-016** · WRONG · fixed `67d7eeb0` · "Change" beside Password sends an email on one click. `C/account/Account.tsx:161`
- **U-017** · WRONG · fixed `693de332`, `3ba4b37d`, `bc4a9d07` · A past due date is accepted and a late report is flagged nowhere. `A/core/routes/cases.py:82`, `A/core/routes/today.py:112`
- **U-019** · WRONG · fixed `4d3044da`, `e088e11b` (checked again 23 Dec by foundation: already so on this branch) · Unfinished steps carry a tick; "Carry on" differs between case home and Today. `W/foundation/ui/CaseHeader.tsx:116`, `A/core/routes/cases.py:38`
- **U-020** · WRONG · fixed `dde00ccc`, `4ebe7fa1`, 9cfdd280 · Counts disagree between screens (questions, profile parts, final check, pages). `F/setup/routes_questions.py:217`, `F/report/checks.py:423`
- **U-030** · ROUGH · fixed `67d7eeb0`, ad6f8cc8 · Two blank seconds on every full load. `W/app/routes.tsx:14`
- **U-032** · ROUGH · fixed `67d7eeb0`, ad6f8cc8 · Today, Cases and Help disappear inside a case. `W/foundation/ui/AppShell.tsx`
- **U-039** · ROUGH · fixed `ab7862ad`, `0d298951` · See U-058.
- **U-040** · ROUGH · fixed `67d7eeb0` · "Where you're signed in" lists raw browser strings. `A/core/auth/session.py:158`, `C/account/Account.tsx:256`
- **U-041** · ROUGH · closed (accessible names exist in code; recheck in the next browser pass) · Icons with no words.
- **U-043** · ROUGH · fixed `bc4a9d07`, `6627d73a`, `5316887b`, f89ea009 · Three date styles; mixed typefaces; labels in capitals. `W/foundation/i18n/dates.ts`
- **U-044** · ROUGH · fixed `ba3389d3`, `6627d73a`, `5316887b`, d906642d · Text under 17 px and links under 52 px. `W/foundation/ui/styles.css:406`
- **U-045** · ROUGH · fixed `67d7eeb0` · Help "Send" greyed with no reason; "Help" not highlighted. `C/today/Help.tsx:46`
- **U-046** · ROUGH · fixed `3ba4b37d` · "See what is due this week" beside "Nothing due this week". `C/today/Today.tsx:148`
- **U-051** · WRONG · fixed `4d3044da` (checked again 23 Dec: already so on this branch) · Step bar reads "Read 0%" until the expert leaves the reader; "Prepare" ticked at "0 of 4". `W/app/CaseLayout.tsx:41`, `W/foundation/ui/CaseHeader.tsx:88`
- **U-058** · WRONG · fixed `ab7862ad`, `0d298951`, `e088e11b`, `766d1a5e`, `35b193b3` · Messages read "Something changed in …", even for "your bundle is ready". `C/account/Messages.tsx:14`
- **U-061** · WRONG · fixed `3ba4b37d` · Your cases: "Where you are" is empty; a search changes the footer and the counts. `A/core/routes/today.py:75`, `C/today/Cases.tsx:131`
- **U-071** · ROUGH · fixed `67d7eeb0`, `35b193b3` · Account: the code is asked before the box is checked; three names for the code; a floating notice; no "Saved" on preferences; team settings for a practice of one. `C/account/Account.tsx:141`, `W/foundation/lib/stepUp.tsx:76`, `C/organisations/OrganisationSettings.tsx:115`
- **U-078** · ROUGH · fixed `693de332`, `3ba4b37d` (checked again 23 Dec: already so on this branch) · Today is a flat list mixing cases; the wrong case under "Pick up where you left off"; a bare number on the bell. `C/today/Today.tsx`, `W/foundation/ui/AppShell.tsx:158`
- **U-079** · ROUGH · fixed `ba3389d3`, `ae41c27d`, d7fd5e95 (checked 23 Dec: no slice screen draws its own radio group now; the organisation switcher is a row of buttons and stays) · Three "pick one" styles; no fixed main button; two page viewers; text links doing a button's job. `W/foundation/ui/SegmentedControl.tsx`, `W/foundation/ui/Choices.tsx`, `W/foundation/ui/PageViewer.tsx`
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
- **R-12** · ROUGH · fixed aaf4acfb, 7539e81a (decided 23 Dec: no new email; neither screen promises one now; the S07 board picture still says "We'll email you") · A case opened with no readable pages sends no email, though Preparing says "we'll email you". Needs new message wording (foundation and pipeline).
- **R-13** · ROUGH · fixed 4a7cc2ac, 2cfbfe53, afbca239, 7341f6c5, 7737442e, 570fedc9, 34a42cad, 60a37ba1, 48ae21c4 · Quality review leftovers: reader and write each hold a copy of the "which question, which side" picker; two "today" helpers; no shared currency-name helper.
- **R-14** · ROUGH · fixed `e5692130` · The report build lock covers slice F builds only, not the supplementary report's rows (slice G).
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

## 13. Re-audit, 23 Dec 2026 (deployed UK cell, two browser sessions, case "Reaudit 23 Dec")

Seen at 890 x 699 and 962 x 763, six screens at 390 wide. Paths are added by the owner who traces each
row. Old rows re-marked above: 34 confirmed fixed, 23 partly, 10 not fixed, 14 not checked (U-005,
U-012, U-013, U-015, U-022, U-027, U-037, U-042, U-045, U-054, U-055, U-059, U-066, U-071, R-12).

### 13.1 BLOCKS, in fix order

- **BLOCKS-003 (rest)** · WRONG · open · A result can still take a flag that belongs to a finding in words printed beside it on the same row, and part of a name can look whole when the rest is on another line or in another column. The words and their places cannot tell either apart; a list of names and units per test in the pack would. Slice A.
- **WRONG-008 (rest)** · ROUGH · open · Two copies can still leave the "not read" and "no facts" lists although they hold something the original does not: a software copy may carry up to six handwritten words of its own (`duplicates.NOTE_WORDS`), and a confirmed copy is never listed even when its original was later taken out as "not this patient" (already so before). Slice A.
- **N-001** · BLOCKS · partly fixed `c4fb3b2f`, `83fc4670` (a field of another kind no longer throws the page answer away; the bundle summary and the couldn't-read screen now name pages with no facts; the cause is not proven: needs per-page analysis rows, T-07b call rows and worker lines from the deployed case; ruled out: source routing, page-class gate, provenance normalising, text layer) · Typed letters and referrals give no facts ("We couldn't pick anything out of this page") on at least 11 of 31 pages, though Find locates their words; the timeline is empty for the period the claim is about and nothing says so. Slice A.
- **N-001** · BLOCKS · partly fixed `c4fb3b2f`, `83fc4670` (a field of another kind no longer throws the page answer away; the bundle summary and the couldn't-read screen now name pages with no facts; one cause found and fixed, WRONG-007 of 25 Dec 2026: a fact whose words hold a masked name was refused; whether it explains these pages is not proven: needs per-page analysis rows, T-07b call rows and worker lines from the deployed case; ruled out: source routing, page-class gate, provenance normalising, text layer) · Typed letters and referrals give no facts ("We couldn't pick anything out of this page") on at least 11 of 31 pages, though Find locates their words; the timeline is empty for the period the claim is about and nothing says so. Slice A.
- **N-038** · BLOCKS · fixed `698d74a6`, `8af7344b`, `2af45083`, `c1b7074d` · The report would go to the address "abc": case details accepts it (N-019), then shows the instructing party as plain text with no edit, no remove and no email; a second party with a real address does not change the sign panel's line. Slices C, F.
- **N-039** · BLOCKS · fixed 62d15205, d774472d, fa2042c6, 647f7967, d8442369, 684cb6e1, 549bb053 (court number and conflicts section printed and inside the build hash; decided 23 Dec: four parts no section can prove, literature, own knowledge, tests and qualified opinion, stay as the expert's own ticks) · The draft PDF has no title page, court or claim number, expert name or registration, or conflicts section (a declaration was entered); the chosen view is nowhere; "Documents list" omits the letter; headings read "Cv"; the "every part the court asks for" check passes on nine hand-ticked boxes. Slice F.
- **N-003** · BLOCKS · fixed `ea08b7a7` · "How I carried out this review" prints raw lines in the court report: "T-04 - model claude-sonnet-4-6 - region anthropic-direct - prompt version 2026-10-17.1 - 1 calls". Slice F. See also the region check in 13.5.
- **N-002** · BLOCKS · fixed `b8544194` · The "Sign and send" tab does nothing and gives no reason while the profile lacks a name, number or signature; `/sign` lands on Final check. Slice F.

### 13.2 WRONG

- **N-004** · WRONG · fixed `30c7771e` (live proof of the slow third read still wanted, see 13.5) · Questions: "couldn't pick out your questions" twice for a letter with a numbered "Questions" paragraph; the third read took over 2 minutes; "Confirm questions" says the letter is still being read while the footer says "Everything is confirmed"; the letter's questions then duplicate hand-typed ones, with no delete. Slice C.
- **N-005** · WRONG · fixed `089f4e44`, `ecf0511b`, `7f814254`, `bdd61c4d` (facts the expert has checked or edited are left as they are) · A handwritten "21/10/24" is read as 21 October 1924. Slice A.
- **N-006** · WRONG · fixed `36cedc31`, `e696946c` · Reader: a mouse click on "More" lands on "Upside down" and turns the page. Slice B.
- **N-007** · WRONG · fixed `1327af91` · Timeline "As the GP saw it on" 15/05/2024 shows 0 of 0 entries; no button clears the date. Slice D.
- **N-008** · WRONG · fixed `e0093fd6` · "Add a question we missed" keeps the last question's text, so the next one is typed inside it; the garbled text is kept as "The letter says:"; an added question cannot be deleted. Slice C.
- **N-009** · WRONG · fixed `cf92d6ae` · Hospital entries are labelled "GP visits"; "As the GP saw it" and "What the GP had in front of them" on a day-unit entry. Slice D.
- **N-010** · WRONG · fixed `6f4618ad`, `83848b89` · Step counts change without the work changing ("Write 0 of 4" on an empty case, "0 of 6", "3 of 9"; "Prepare 2 of 2" ticked, then "2 of 5"); Your cases and Today say "Read" for a case at Final check. Foundation.
- **N-011** · WRONG · fixed `ec586913` · "There were no pages we couldn't read" while two pages say "hard for us to read" and 11 gave nothing. Slice B.
- **N-012** · WRONG · fixed `3db711ab` · "Save and finish later" on an empty form creates an empty "New case" with no message. Slice C.
- **N-013** · WRONG · fixed `193d70ab` · Bundle summary says "Sorted by source and date"; the reader runs in upload order. Slice A.
- **N-014** · WRONG · fixed `9219fcb3`, `5090ee89` · Ask for what's missing drafts an email with two empty lists, and "Send from my email" records a request that was never sent. Slice A.
- **N-015** · WRONG · fixed `e4f35352` · Clicking a fact puts "[[cite:1]]" into the opinion box. Slice E.
- **N-016** · WRONG · fixed d9282ab1 (test; code was right since bd4dcf8a) · A causation question offers the breach views and the breach test. Slice E.
- **N-017** · WRONG · fixed `42dd38d6` · Choosing the kind "Causation" makes the card say "You marked this question as outside your expertise". Slice C.
- **N-018** · WRONG · fixed 422c3b5a (migration 0341; T-04 prompt 2026-12-23.1, recorded offline; not yet run against a live model) · The firm is put in "Their name"; defendants, patient name and date of birth are in the letter and none is filled. Slice C.
- **N-019** · WRONG · fixed `698d74a6`, `907a7fda` · "abc" is accepted as an email address; "Date received" accepts 1 January 2030 with no warning and no "Saved". Slices C, A.
- **N-020** · WRONG · fixed `795ea33b` · Preparing: "31 pages from 2 files" (one file's pages); "Last change just now" for 20 s; "About 1 minute left" for over a minute; no estimate for the first two minutes. Slice A.
- **N-021** · WRONG · fixed `e685c6fb` · Reader "Keyboard shortcuts" does nothing. Slice B.
- **N-022** · WRONG · fixed `2bcb2ea3` · Timeline header "38 entries", footer "Showing 1 of 37"; the question filter offers Q1 to Q5 when two exist. Slice D.
- **N-040** · WRONG · fixed ed75b774, 891f8929, f456c985, f84313aa (a number with no body chosen asks for the body first) · Profile: "Save your details" on an empty form answers "Saved"; "abc" is accepted as a registration number. Slice C.
- **N-041** · WRONG · fixed 425c594b, 735f92d5, dbfe6c3b (older opinions filled by migration 0515, R3-04) · A question counts as answered on a chosen view with an empty box and not on text with no view; an out-of-expertise causation question needs a breach verdict; the count changes only after a reload. Slice E.
- **N-042** · WRONG · fixed `5e730b49` (it was real: a pending save was dropped on leaving the question) · Opinion text typed then "Next question" about 4 s later was gone on return (box focused by script; repeat by hand). Slice E.
- **N-043** · WRONG · fixed 204c7f16 · Ticking the nine court-part boxes quickly gives "Something went wrong" and keeps one tick. Slice F.
- **N-044** · WRONG · fixed `ab2dda68`, `c1b7074d` · Code box: "Carry on" when empty answers "Something went wrong"; "before this" names nothing; the button behind already reads "Signing…". Foundation, slice F.

### 13.3 ROUGH

- **N-023** · ROUGH · needs-check ae710a31 (toolbar and type kept; the pane width needs a look in a browser) · The letter viewer on Questions has lost its styling, is 385 px wide, and its toolbar slides off on zoom. Foundation, slice C.
- **N-024** · ROUGH · fixed 204c7f16 · "Check my report" on Your report only opens Final check; stale results stay until re-run; each card's heading states the opposite of its problem. Slice F.
- **N-025** · ROUGH · fixed `19dac2a9` · With all confirmed, question 2 still shows "Confirm"; "Save the wording" confirms without saying so. Slice C.
- **N-026** · ROUGH · fixed 222398d8 · "Nothing was saved. Please check the boxes marked above." at the bottom with no move to the box; old errors stay after the fix; a browser bubble on the identifier "Check"; conflicts shows a red error before typing. Slice C, foundation.
- **N-027** · ROUGH · needs-check e696946c, 07262b08, 371e8058, 348aebe9 (all parts done in code; not yet seen in a browser) · At 890 wide: 210 px header, about 300 px of page in the reader, the wheel scrolls the page box, sticky footers cover 150 px, menus open as full-width sheets, missing margins, cut-off Find list, overlapping buttons on the chart panel. Foundation, slices B, D.
- **N-028** · ROUGH · fixed `03138175` · A mistyped case address says "We couldn't load this. Please try again." Foundation.
- **N-029** · ROUGH · fixed d7fd5e95 (shared pick-one; slice screens with their own radios are listed under U-079) · Six "pick one" styles. Foundation.
- **N-030** · ROUGH · fixed `5989fbc7` · Two identical "Your bundle for MA test is ready" messages. Slice A, foundation.
- **N-031** · ROUGH · fixed 9cfdd280, 5e781585 · Today: "Your profile has 4 things missing" under a case against "0 of 5 done"; two unnamed "New case" rows; "Start a new case" looks switched off and gives no sign of the press. Foundation.
- **N-032** · ROUGH · fixed `5725c5f8` · "We weren't sure of these words" does not show which words. Slice B.
- **N-033** · ROUGH · fixed 921376be, 7b5fac24, bf253f67, 891f8929 (the more-time line says "you"; read in code, not seen in a browser) · The 14-more-days box does nothing while the email is being edited; its line names the recipient in the third person. Slice A.
- **N-034** · ROUGH · fixed 204c7f16 · Currency lists every world currency. Slices F, C.
- **N-035** · ROUGH · fixed `6a44f552` · "A note to send" has no Copy, Send or Close. Slice C.
- **N-036** · ROUGH · fixed c53d2c5f, 2cfbfe53, cbc48e69; the question's own dates and the confirmed period are used since WRONG-014 (`fix/qa-wrong-014`) · Unrelated guidance shown as "In force on the day"; the day is taken from the one checked fact, not the question's period. Slices D, E.
- **N-037** · ROUGH · fixed `84ad58cc` · Points against says "Points done" with one neutral fact and nothing on either side. Slice E.
- **N-045** · ROUGH · fixed 204c7f16 · "Download PDF" replaces Avodeck in the same tab, titled "(anonymous)"; "Download Word" gives no sign. Slice F.
- **N-046** · ROUGH · fixed e5692130, ca9fb90b, 75812eb1, e2e7f748, 8225dc20, 2f975434, c4953a3e · Court shows two tabs on some screens and ten on others; before sending, "New records" says "since you served" and court actions are open. Slices G, H, I, foundation.
- **N-047** · ROUGH · fixed 68eb0124, 515ada0c, 204c7f16 · An empty case: reader "We couldn't load this", timeline "Nothing matches", report with 14 sections to do; each should say "Add the records first". Slices B, D, F.
- **N-048** · ROUGH · fixed 348aebe9 · At 390 wide the header, step bar and tabs take 430 to 615 px of 699. Foundation.
- **N-049** · ROUGH · fixed d906642d (help still says "Please call us instead." with no number: wording for the founder) · Help is one form with no guidance, phone number or links to terms and privacy. Foundation.
- **N-050** · ROUGH · fixed ae710a31, a811ed2e, 542a1814 ("3 of 5" stays, decided 23 Dec; Escape on change-email was already so) · Profile shows saved answers inside what look like empty boxes; "3 of 5 done" counts optional parts; eight sessions that cannot be told apart; "Remove my custodian" with none set; Escape does not close change-email. Slice C, foundation.
- **N-051** · ROUGH · fixed `375b90b6` · Case home: "Instructions · 1 file · 0 pages", "Carry on reading from page 31" with every page read; three looks for a destructive action. Slice A, foundation.

### 13.4 Smaller items (all ROUGH)

- **A-01** · ROUGH · fixed d7fd5e95 · Dialogs do not close on a click outside; two inline forms do not close on Escape. Foundation.
- **A-02** · ROUGH · fixed 0b2a07f4 · Conflicts: "Not known yet" looks like a button; "5 questions" above six rows. Slice C.
- **A-03** · ROUGH · fixed 0b2a07f4 · "Answer timing only" makes no visible change; "Got a further letter or phone call? Add it" lands at the top of case details. Slice C.
- **A-04** · ROUGH · fixed 05fb469a · Opinion: no jump between questions and no "previous"; "Earlier versions" opens below the fold with no restore; "Your view" twice. Slice E.
- **A-05** · ROUGH · fixed f89ea009 (the footer wording is unchanged, an existing test pins it) · Your cases: no column headings at 890; dates with no year; the footer names the side two ways. Foundation.
- **A-06** · ROUGH · fixed b835cc14, 59b27084 (each source opens its first page; the short source links are about 29 px tall) · Bundle summary: no example for "How it was obtained"; an empty save closes silently; "Not added" and "Add" run together; the stack cannot be clicked. Slice A.
- **A-07** · ROUGH · fixed 0b2a07f4 (name limit and percentage; landing on case details stays, as the 22 Dec redesign asks only for files and a name first) · New case: no length limit on the name; no percentage while sending; lands on case details, not Preparing. Slice C.
- **A-08** · ROUGH · fixed 0b2a07f4, f84313aa · Case details: two boxes labelled "Their name"; three names for one person; Enter submits the form; no date format in the error; one save button at the bottom of 15 boxes. Slice C.
- **A-09** · ROUGH · fixed fd138544, ecfb9da9 ("Whole page" uses the window height, also after a zoom; the More menu reopening was tried at three widths and not seen again) · Reader: every word is a tab stop; no delete of a note; no mark unread; link colour; "Whole page" gives 32%; "?" or a click reopened More. Slice B.
- **A-10** · ROUGH · fixed `fa27f5c7` · Fact cards file text under "History", "Examination" by the system's judgement; mixed typefaces. Slices A, B.
- **A-11** · ROUGH · fixed c734fb0f, 371e8058 · Timeline opens on a window hiding 17 of 38 entries; an undated entry shows "1/7/9% 02:10"; chart columns cut off. Slice D.
- **A-12** · ROUGH · fixed 56eeaee4 (the title "Points against" stays: glossary decision 22 Dec) · "Points against" holds both sides; the question picker cuts both questions to the same words. Slice E.
- **A-13** · ROUGH · fixed 427619c7, fa2042c6 (the hint per section shows, pinned by a test) · Report: editor buttons in the paper's serif; no hint per section; the chronology prints the date twice; "[p.31]" on an opinion sentence; paragraph numbers begin mid-section. Slice F.
- **A-14** · ROUGH · fixed 204c7f16, ddfa6552, 0b0b91cc (decided 23 Dec: a stated age is compared with the date of birth at the fact's own date, give or take a year; a disagreement warns and does not block, as the age may be a relative's; "buttons turn into links" not reproduced) · "Ages agree with the date of birth: We couldn't check this yet" never resolves; buttons behind the code box turn into links. Slice F.
- **A-15** · ROUGH · partly fixed 427619c7 (the total shows minutes under an hour; why 25 minutes was recorded as 17 is not looked into) · Time shown "0 h 17 m" after about 25 minutes. Slice F.
- **A-16** · ROUGH · closed (decided 23 Dec: court orders and hearings stay open before a report because directions come first; the rest is refused, `e5692130`) · Court actions open on a case with no report. See N-046.
- **A-17** · ROUGH · fixed `375b90b6` · Case home: "Where you are" looks like radio buttons; a red "Remove" beside "Open". Slice A.
- **A-18** · ROUGH · fixed d7fd5e95 (decided 23 Dec: "Start a team" stays for a practice of one) · Account: no gap between "Send the links" and "Cancel"; "Start a team" for a practice of one. Foundation, slice O.
- **A-19** · ROUGH · fixed d906642d · Messages: 26 px links; "Mark as read" touches the card edge. Foundation.
- **A-20** · ROUGH · fixed 3b096e35 (the code stays on every delete, rule 10; the question now says why it is asked) · Deleting an empty draft asks for the phone code. Slice H.

### 13.5 Needs a check outside the code, and decisions wanted

- **Region (rule 5):** the report appendix shows a call logged as model `claude-sonnet-4-6`, region `anthropic-direct`. Founder confirmed on 23 Dec 2026 that the live cell calls the model provider directly, not the London in-region route. This is outside rule 5 and ADR 0021 as written: open until the live cell is moved to the in-region route or a decision record accepts the direct route. No real patient records should be uploaded while it stands, and nothing shown to experts may say records are processed only in the UK.
- N-042: repeat by hand.
- Not tested at all (needs the phone code or a sign-out): sign and send, the recipient's email, the locked sent report, every Court tab after sending, supplementary report, trial pack, witness box offline, close, retention, certificate, delete, invoice, the Word file, sign-in tests, transcript, "not this patient", clips, dictation, keyboard-only, 200% zoom, 967 wide.
- Proposals needing a product decision (not built until decided): ask for name, number and signature at first sign-in; letter and details on one full-width screen; collapse the case header in the reader; "None of these apply" on conflicts; timeline opens on the whole record; rename "Points against" to "Points for and against"; "served" to "sent" (the glossary decision of 22 Dec keeps "served").
- Decided 23 Dec (decisions deferred by the founder): a page marked read is never marked unread again (A-09). The state machine says read does not go back, and the blind read depends on it.
- Decided 23 Dec (decisions deferred by the founder): the timeline opens on the whole record (A-11).
- Test data to remove from the live account: cases "Reaudit 23 Dec" (`4ae14877…`) and empty "New case" (`d6a71359…`); profile test values (registration number 1234567, hourly rate 200, role "GP partner (test)", the drawn signature).
- Decided 23 Dec (decisions deferred by the founder): "None of these apply" is not added to conflicts; each question is answered on its own, so the declaration says what the expert saw (R6-02).
- Decided 23 Dec: N-018 and R4-11 are proven on recorded answers only; no paid live run was made. The first live letter read after deploy is the check.
- Decided 23 Dec: the region item stays open. Recommendation: move the live cell to the London in-region route; only the founder can switch it.
- Decided 23 Dec: R-15 is left open; widening who may read a case key needs the founder's decision and a security review.
- Decided 23 Dec: address removal is anchored only (R6-01). Unlabelled addresses with no postcode on the line are no longer removed before the AI reads a page; names, dates of birth, identifier numbers, phones, emails and postcodes still are.


### 13.6 Review of the re-audit fixes (correctness and quality, 23 Dec)

- **R2-01** · BLOCKS · fixed `bb5ba876`, `c1b7074d` · caused by `30c7771e` · A question can be deleted after its opinion is written and the draft built; the draft stays current, later questions renumber, and the report can be signed with the deleted question's opinion. supabase/migrations/0382_setup_expert_question_edit_remove.sql:71, api/app/features/report/checks.py:366. Slices C and F.
- **R2-02** · BLOCKS · fixed c1b7074d, 3b8fdb32 (settled by R4-01) · caused by `2af45083` · Details saved while a report is being built print the old value but pass the outdated-details check. api/app/features/report/jobs.py:194. Slice F.
- **R2-03** · WRONG · fixed 5a9c19e7 (settled by R6-01; what is no longer caught is listed there) · caused by `6e8c8a38` · The address rule removes clinical text before the AI reads it ("2 WEEKS CLOSE", "48 HOURS CLOSE", a dose followed by "HIGH STREET" on the next line) and misses lower-case and ranged addresses. packs/jurisdiction/gb-eaw/identifiers.py:19. Foundation.
- **R2-04** · WRONG · fixed `c1b7074d` · caused by `8af7344b`, `2af45083` · Signing is refused when the instructing party has no email even if the report is not going by email; with no instructing party at all, an email serving is recorded with no address. api/app/features/report/routes_sign.py:103. Slice F.
- **R2-05** · ROUGH · fixed `bb5ba876` · caused by `42dd38d6` · The expert's "No" to outside expertise is overwritten by the pack's view when the kind changes on a suggested question. api/app/features/setup/routes_questions.py:411. Slice C.
- **R2-06** · WRONG · fixed `8fa1d820` · caused by `9219fcb3` · "I've sent it" is kept only on the screen; leaving loses it and the request is never recorded as sent. web/src/capabilities/pipeline/AskInstructingParty.tsx:294. Slice A.
- **R2-07** · ROUGH · fixed 3f416107 (migration 1024) · caused by `30c7771e` · Support counts include removed questions. supabase/migrations/1011_organisations_support_diagnostics.sql:113, supabase/migrations/1021_organisations_bundle_rls.sql:87. Slice O.
- **R2-08** · ROUGH · fixed dbaac041 · caused by `e4f35352` (the raw markers had the same weakness) · A citation pasted into another question can attach to that question's fact with the same number and page label. web/src/capabilities/write/citeText.ts. Slice E.
- **R2-09** · ROUGH · fixed `ecf0511b`, `7f814254`, `77c3aba7` · caused by `089f4e44` · The reader and the bundle step can read a two-digit year differently (latest printed date against the day received). api/app/features/reader/timeline_date.py:55, api/app/core/contracts/fact_dates.py:52. Foundation, slices A and B.
- **R2-10** · ROUGH · fixed 03dab544, 7f814254, 4c8a0aa5, 1d3a7348 · caused by `8af7344b` · Three email-address checks that disagree, plus a browser copy. api/app/features/setup/routes_case.py:316, api/app/features/report/routes_sign.py:97, api/app/features/pipeline/schemas.py:252. Foundation, slices C, F, A.
- **R2-11** · ROUGH · fixed 1d3a7348, fa2042c6, 6a58b784, 0b0b91cc (only the pack `section` is used) · caused by `d774472d` · Report section keys are written in slice code (rule 11); a one-word section counts as present. api/app/features/report/checks.py:602. Slice F and foundation.
- **R2-12** · ROUGH · fixed bddb48cf, 7f814254, 09fafc50, 7254b912, 4c8a0aa5, 3e6809db (bundle step checked: no unused copy left) · caused by `68eb0124`, `515ada0c`, `6a44f552`, `c4fb3b2f` · The same "no records", page-list and note-to-send pieces are written two or three times; the setup copy fails silently. web/src/capabilities/reader/NoPages.tsx:10, web/src/capabilities/understand/NoRecords.tsx:10, web/src/capabilities/setup/shared.tsx:204. Foundation, slices A, B, C, D.
- **R2-13** · ROUGH · fixed `c1b7074d` · caused by `2af45083` · Migration 0616 has no down file. supabase/migrations/0616_report_front_matter.sql. Slice F.
- **R2-14** · ROUGH · fixed `bb5ba876`, `c1b7074d` · caused by `30c7771e` · Soft removal of questions and the remove-instructing-party route are missing from the behaviour index, data dictionary and architecture. docs/spec/behaviour-index.md:44. Slice C.

### 13.7 Second review, finished lanes (23 Dec)

- **R3-01** · WRONG · fixed dbfe6c3b (the sentence is found in the words on screen; if it changed or appears twice nothing is placed and the screen says to press again) · caused by `25a0e4e5` · "Add the page" uses a place in the saved text against the unsaved text, so the page reference can land in the wrong sentence. web/src/capabilities/write/Opinion.tsx:521. Slice E.
- **R3-02** · WRONG · fixed 5adb5de0 (claimed only when nothing in the bundle is unread; a failed or paused second upload holds the notice until its pages are read) · caused by `5989fbc7` · With batch reading on, the "ready" notice is claimed against the newest upload in the whole bundle: a first upload can announce "ready" while a second is unread, and the second's notice is lost. api/app/features/pipeline/repo.py:1273. Slice A.
- **R3-03** · ROUGH · fixed 5adb5de0 · caused by `8fa1d820` · "I've sent it" answers 404 for good when the kept email lists a set-aside page that was later returned to the bundle. api/app/features/pipeline/router.py:686. Slice A.
- **R3-04** · ROUGH · fixed dbfe6c3b (migration 0515 fills older opinions from the sealed length; a box holding only blank space counts as words until saved again) · caused by `425c594b` · Opinions saved before the change count as answered on Today and not on the opinion screen until saved again (no backfill). supabase/migrations/0514_write_opinion_has_words.sql. Slice E.
- **R3-05** · ROUGH · fixed 3e6809db, 1180f7ad, dbfe6c3b, ecfb9da9, 40c962b4 (`date_anchor` is still stored and loaded with no reader: left, removing it changes the schema) · Quality leftovers: 15 px step numbers on case home (`375b90b6`); the reader banner cut to one line on narrow windows (`07262b08`); two copies of the served check and of the report build lock (slices G, I, F: move to core contracts); two copies of the "not served yet" page (slice G); a dead style rule and a one-line mail re-export (slice A); the legal-test assertion in `test_write_workspace.py` compares production with itself.

### 13.8 Third review, report and timeline (23 Dec, code read only)

- **R4-01** · BLOCKS · fixed 3b8fdb32 · caused by `c1b7074d`, `1d3a7348` · A changed expert name can be signed over the old one: the title page keeps "Prepared by" the old name while the signature block carries the new one, because the build hash leaves the name line out. Decided 23 Dec (settles R2-02): the name is part of what is checked, so a change of name asks for the check again. `api/app/features/report/assemble.py:462-470,669-679`, `api/app/features/report/routes_sign.py:215-219`, `api/tests/http/test_report_sign.py:311`
- **R4-02** · BLOCKS · fixed 8f745234, 0b0b91cc · older than this branch · Writing changed after the final check can still be signed: the older words are sealed and the screen still says ready. Sign must refuse when an opinion or section text is newer than the check. `api/app/features/report/routes_sign.py:142-190`, `api/app/features/report/routes_final_check.py:163`, `api/app/features/report/checks.py:373`
- **R4-03** · BLOCKS · fixed a8fe3544, 3b2aac81 · caused by `427619c7` · Taking the leading date off an entry also takes a minus sign or the dash of a range: "12/03/2021 -2.5 T-score" prints as "2.5 T-score". `api/app/features/report/assemble.py:48,786`
- **R4-04** · ROUGH · fixed e0df5a5c, 352b2bd4 · caused by `735f92d5` · "Fix it" for a missing view can open a question that is already answered, because question types with no views are counted. `api/app/features/report/checks.py:659`
- **R4-05** · ROUGH · fixed fc7d9a09 · caused by `204c7f16` · The final check runs again on reload or on Back after "Fix it", and is asked for by someone who may not build. `web/src/capabilities/report/FinalCheck.tsx`
- **R4-06** · ROUGH · fixed 0b0b91cc (the correction-by-email item is left, as decided) · Report leftovers: the sign module still says signing needs an email address; launch section keys sit in report code as a fallback (goes when the pack `section` key lands, R2-11); a correction recorded as sent by email is accepted with no address (decided 23 Dec: left, it records a serving already made; the comment stays). `api/app/features/report/routes_sign.py`, `api/app/features/report/routes_serve.py:166`
- **R4-07** · WRONG · fixed 4ce5bb7a, 9d79653d · caused by `c53d2c5f` · When no question matches a topic, guidance that has a topic is folded under "not matched" though nothing was asked about it. `api/app/features/understand/guidelines.py:42`
- **R4-08** · ROUGH · fixed 69ef0715 · caused by `c734fb0f` · An undated timeline entry whose words are a well-formed date loses its words; and the ribbon test now checks only the last request. `web/src/capabilities/understand/TimelineBoard.tsx:36`, `web/src/capabilities/understand/Timeline.test.tsx`

- **R4-09** · ROUGH · fixed c348dc5a, ebe7be1c, e5424f0d, 6bb1851a, b45b59ad (the local casts go with the one client regeneration) · Quality leftovers, set-up, report and timeline: the profile screen repeats the server's registration rules (`web/src/capabilities/setup/Profile.tsx`, `f84313aa`); a stale comment and three unused wording keys; `setup/mail.ts` kept for one test; the prefill field list written twice (`api/app/features/setup/routes_prefill.py`, `422c3b5a`); a third pack-date reader in report (`427619c7`); the upload hook drops the fraction so set-up wraps it; a fold on the consultation screen under 52px (`c53d2c5f`); two tests that read CSS source (`setup/Looks.test.ts`, `report/Report.test.tsx:414`); local casts until the client is regenerated.

- **R4-10** · BLOCKS · fixed 027759de · caused by `422c3b5a` (the typed path is older) · A two-digit year of birth is stored in the future ("04/03/61" becomes 2061), so the real date is no longer masked before the AI reads a page (rule 7). Decided 23 Dec: a year needs four digits, a future date of birth is refused, and an impossible month is refused in every date order, not swapped. `api/app/features/setup/identity.py:24`
- **R4-11** · BLOCKS · fixed 639b32ed (migration 0342; prompt 2026-12-23.2, recorded offline; a queued read waits until the name is saved) · caused by `422c3b5a` · The letter is read by the model as soon as it is uploaded; with no name recorded yet there is nothing to mask, and the prompt now asks for the person's name and date of birth (rule 7). Decided 23 Dec: the model is not asked for the name or date of birth of the person the case is about, stored suggestions for them are deleted, and the letter is read only once that person's name is recorded. `api/app/features/setup/prompts/t04.md`, `api/app/features/setup/routes_prefill.py`, `web/src/capabilities/setup/shared.tsx`
- **R4-12** · WRONG · fixed 4f9b67f6 · caused by `422c3b5a` · Case details: a firm from the letter with no person's name blocks the whole save, due date included; and when a date of birth is refused the instructing person is already saved, their suggestions are never settled and come back after a reload. `web/src/capabilities/setup/CaseDetails.tsx`
- **R4-13** · ROUGH · fixed 5e781585 · older than this branch · A registration body the pack does not list accepts any number through the API. Decided 23 Dec: where the pack lists bodies, one not listed is refused. `api/app/features/setup/routes_profile.py`

### 13.9 Fourth review, shared screens and core (23 Dec, code read only)

Checked with no defect: a fresh migration run ends with the right case purge (0089 only adds the column, 9018 is the last definition); the purge guard was not weakened; the court number is covered by the access checks, row-level security and the purge.

- **R5-01** · BLOCKS · fixed 5a9c19e7 (settled by R6-01) · caused by `e4cb07a9` · The house-name rule also removes up to three capitalised words before the house name, so "Penicillin Allergy Rose Cottage, Mill Lane" loses the allergy before the AI reads the page. Decided 23 Dec: the rule removes the house name and what follows it, never the words before. `packs/jurisdiction/gb-eaw/identifiers.py:60`
- **R5-02** · WRONG · fixed 5a9c19e7 (settled by R6-01) · caused by `e4cb07a9` · The address rules still lose clinical text ("2 wounds healing close, no infection", "Tube 2 fingers part way, resited") and still miss addresses in capitals or lower case, "The Old Rectory, Church Road", and a house name before a town or a numbered street. `packs/jurisdiction/gb-eaw/identifiers.py:54,59`
- **R5-03** · WRONG · fixed a4cfdc36, e68dbb16 (decided 23 Dec: the loading header keeps a test id, not the banner role, so 14 other tests cannot pass before the real header arrives) · caused by `ad6f8cc8`, `f89ea009` · Two tests were made weaker inside fix commits: the first-load test no longer checks the banner role, and the cases-list test no longer needs the year beside the date. `web/src/app/FirstLoad.test.tsx:11`, `web/src/capabilities/today/CasesColumns.test.tsx:13`
- **R5-04** · ROUGH · fixed 420cc74b · caused by `7341f6c5` · The shared date reader misreads a year-first date written with spaces ("2020 03 04" gives 3 April under day-first) and accepts the year 0020. `api/app/core/dates.py:31`
- **R5-05** · ROUGH · fixed 2eacb31e (migration 0090) · gap left by `647f7967` · A replacement case copies the court track but not the court number. `supabase/migrations/0034_foundation_replacement_once.sql:51`
- **R5-06** · WRONG · fixed e0f55646, dae4952b · caused by `2f975434` · Trial screens now need a served main report where any served version was enough before, and the trial-specific refusal wording is lost. Decided 23 Dec: trial keeps the earlier rule (any served version) and its own wording. `api/app/core/contracts/served.py:73`
- **R5-07** · ROUGH · fixed 811a55b7 · Leftovers: two copies of the report build lock remain (`api/app/features/after_serving/common.py:148`, `api/app/features/report/jobs.py:146`); no route test for reading or changing the court number or for a refused role; the client types do not yet carry `court_number` (goes with the single regeneration).

- **R5-08** · WRONG · fixed b000ffa2 · shown up by `3d2d5a5a` (older than this branch) · The support accounts screen draws "Create an account" to someone who is not staff until the list call answers; the server still refuses them. `web/src/capabilities/organisations/SupportAccounts.tsx:41`
- **R5-09** · ROUGH · fixed 3d2d5a5a · caused by `ad6f8cc8` · The loading page's hidden heading let two tests pass before the real screen arrived; the heading is gone and four unused wording keys are deleted. `web/src/app/LoadingPage.tsx`

### 13.10 Fifth review, late fixes (23 Dec, code read only)

Checked with no defect: name, court number and conflicts inside the build hash; minus signs and ranges kept; one build lock for slices F and G; the letter waits for the name; the served rule and trial's use; migration 0090; the custodian read; no test weakened in the range.

- **R6-01** · BLOCKS · fixed 5a9c19e7 (tests 6fcbb313, 49ab005e). Known limit, accepted: an address with no label and no postcode on its line is no longer removed (nor lines above a postcode line or below a label line, towns and counties, "Home: 12 Mill Lane" with no postcode, a postcode more than four words away, "address 12 …" with no colon); the name, date of birth, identifier number, phone, email and postcode rules are unchanged. A label can still anchor across line breaks where the prompt joins a page into one line · caused by `889e2b63` · The address rules remove clinical text before the AI reads a page: "Epworth score 18 should not drive, informed." loses the score and the advice; "Rose Cottage, asthma, RH8 0AA" loses "asthma"; "Nursing home 3 ulcers nearly close" loses the ulcers; "penicillin cottage, mill lane" loses the drug. Decided 23 Dec (third fault in these rules, settles R5-01 and R5-02): an address is removed only when anchored, by a postcode on the same line or an address label ("lives at", "address:"), and then only the house and street words between the anchor and the number or house name; the unanchored "drive", "close", "way" and house-name rules go, and no rule crosses a line break. Clinical words win; the postcode, name, date of birth and identifier rules are unchanged. `packs/jurisdiction/gb-eaw/identifiers.py:368,372,388`. Foundation.
- **R6-02** · WRONG · fixed 1d4da67c (test 8f708c99) · caused by `549bb053` · With no conflicts the signed report prints a sentence the conflicts screen never showed. Decided 23 Dec: the report prints the wording the expert saw and declared (`statement.none`). `api/app/features/report/assemble.py:648`. Slice F.
- **R6-03** · WRONG · fixed 60a70bbb (test 1f76a08a); weekday-prefixed dates are refused too · caused by `e5424f0d` · A date of birth with a trailing full stop falls through to a guessing reader that swaps day and month ("1961.13.12." saves as 13 December), against R4-10. Decided 23 Dec: trailing punctuation is trimmed, and a date of birth the shared reader cannot read is refused, never guessed. `api/app/core/dates.py:48`, `api/app/features/setup/identity.py:29`. Foundation, slice C.
- **R6-04** · ROUGH · fixed e3a71fd6 (test 8f708c99; migration 0617 stores a hash of the writing the draft was built from) · caused by `0b0b91cc` · "Writing changed after the check" compares two transaction start times, so a save in flight as the build starts can be missed and the older words sealed. Compare what the build read (the build hash of the current writing) instead of times. `api/app/features/report/checks.py:95`. Slice F.
- **R6-05** · WRONG · fixed 8d1aaadb, 3cf19b51 · caused by `d8442369` · Conflicts: the "cases about the same person" warning is hidden while the case pack loads, if it fails to load, or if it has no subject word. `web/src/capabilities/setup/Conflicts.tsx:133`. Slice C.
- **R6-06** · ROUGH · fixed 387b5c06, e3a71fd6, a9139f29, c8a44834, 3cf19b51, c5b41c30 (the after-serving test stays: it pins that three modules share one lock function, which is the point of R5-07) · Quality leftovers: age phrases written in report code, not the pack (rule 11, `api/app/features/report/words.py:151`); "is this draft out of date" put together in three places (`routes_final_check.py:166`, `routes_sign.py:168`, `checks.py`); a test that only checks three modules import one function (`api/tests/unit/test_after_serving_report_turn.py:7`); "Last used" built from two pieces (`web/src/capabilities/account/Account.tsx`); a stray comment (`web/src/capabilities/setup/Profile.tsx:725`); unused `.pl-excerpt` and `bundle.source_pages_*` (`web/src/capabilities/pipeline/pipeline.css:110`, `pipeline/words.ts:102`).
- **R6-07** · WRONG · fixed 671959ca (test 4fa91ea2); not checked in a browser · Replace the named expert (behind flag `replacement_case`): the screen posts `{person_id}` but the server requires `named_expert_id` and `instructing_party_consented`, so every request is refused. Found when the client was regenerated (811a55b7). Decided: the screen sends both, with a tick the user must set saying the instructing party has agreed. web/src/capabilities/organisations/CaseTeam.tsx, api/app/features/organisations/schemas.py:88

### 13.11 Found by the full test run on the pull request (23 Dec)

- **R7-01** · WRONG · fixed 06e9a9dc · caused by `07262b08` · On a phone the reader's "Full screen" was hidden and not offered under More, so it could not be reached. `web/src/capabilities/reader/reader.css`. Slice B.
- **R7-02** · WRONG · fixed 98826a95 · caused by `bb5ba876` · Deleting a question that has the expert's writing on it answered a plain "conflict", not the reason. `api/app/features/setup/routes_questions.py`. Slice C.
- **R7-03** · WRONG · fixed b23923fb · caused by `6f4618ad` · One empty count blanked a whole step on the step bar (reading showed nothing though pages were read). `api/app/core/step_progress.py`. Foundation.
- **R7-04** · WRONG · fixed 65ec8ab7 · caused by `c4fb3b2f` · The page-facts answer format declared a second, open `fields` object, against the closed-and-bounded rule for AI output. `api/app/features/pipeline/extract.py`. Slice A.
- **R7-05** · ROUGH · fixed 45950d5d · The timeline heading read "1501 entries" beside a foot reading "1,501". `web/src/capabilities/understand/Timeline.tsx`. Slice D.
- **R7-06** · ROUGH · open · older than this branch (`ea870afe`) · The timeline speed test is titled "under one second" but allows 5 seconds; measured locally at 948 ms for the list and 275 ms for the chart. Tighten the limit or change the stated number. `web/e2e/understand/screens.spec.ts`. Slice D. The server side is separate and fixed 25 Dec 2026 (ROUGH-019): on a 900-page made-up case the timeline request ran one statement for each thing to look at, and its lists again for every entry. This row stays open for the browser test's limit.

## 14. Focused review audit, 24 Dec 2026 (browser session, case "Mrs A", 900 pages)

Recorded at `0216c136` (branch `feat/focus-union-routes`). The tester stopped at the final check; nothing
was signed, served, sent, exported or deleted. No screenshots were saved. Paths are added by the owner
who traces each row. Left on "Mrs A": focus switch on; period 1 March to 31 August 2024, confirmed;
"ferritin" and "FBC" ticked on Issue 5; page 129 read; report preview rebuilt once.

### 14.1 BLOCKS, in fix order

- **FR-01** · BLOCKS · fixed `fb725a6e`, `3e172161` (a crash inside a case now keeps the case bar and offers "Go to Today") · "No link found by the computer" (1,723 entries, `/read/piles?pile=none`) shows "Something went wrong" on 4 of 4 tries, before and after a re-sort; the error page has no header or way back. Console: `TypeError: Cannot read properties of undefined (reading 'length')` in `Piles`. Those entries are reachable only in page order, which breaks "nothing is hidden". Slice B.
- **FR-02** · BLOCKS · fixed `d13fa3e8` (cause: confirm added the pack's words to every kept issue and accepted them, `F/setup/routes_focus.py`; migration 0384 unticks words nobody ticked on existing cases, not yet applied anywhere; review fixes R9-01 to R9-07 open) · Issues with nothing confirmed: Issues 3 and 4 show no words and the foot reads "0 words ticked". After ticking two words on Issue 5 and choosing "Confirm issues", Issues 3 and 4 each gained 16 pre-ticked words never shown ("haemoptysis", "raised PSA", "lump") and the foot read "34 words ticked". Slice C.
- **FR-03** · BLOCKS · fixed `3619b9a4` (the appendix says where the words came from, never that they were accepted) · Appendix paragraph 15.19 then says "Some of the words above were suggested by Avodeck. I accepted each one", which is untrue for words the expert never saw (FR-02). The appendix must say only what the expert did. Slice F (with C for the stored origin of each word).

### 14.2 WRONG

- **FR-04** · WRONG · fixed `1d0c0e0e`, `861bd0f8` (the signing rule already followed 0048: an unread must-read entry stops signing. The fault was a final check from before the issues were confirmed being shown as current, `F/report/routes_final_check.py:132`. Left for the founder: results link to up to 50 pages, not named entries; 0048 does not ask for names) · The signing check ignores focused review: it is blocked until every page is read ("Every page is read · 853 found"), names no entry, and "Fix it" opens page 27 in page order. Expected (decision 0048): blocked by unread must-read entries, each named, and "Fix it" opens the first of them. Slice F.
- **FR-05** · WRONG · fixed `c5a9b1c8`, `ecb25026`, `48ecd537` (853 was the number of places to fix, not unread pages; the reader wrongly counted pages set aside; both screens now say pages read and pages to go) · The final check counts 853 unread while the reader says "849 to go". Slices F, B.
- **FR-06** · WRONG · fixed `a916e264` · From an entry opened in "Read first" (`/read/129`), "Next page" after marking read goes to page 130 in page order, not the next entry in the reading order. Slice B.
- **FR-07** · WRONG · fixed `a916e264` · The spot check has no way in that the tester could find (it may sit behind FR-01); the appendix says "I have not yet checked a sample". Prove the way in once FR-01 is fixed. Slice B.
- **FR-08** · WRONG · fixed `7348b1f3`, `e8656618`, `4cc443a2` (a draft built with older wording, date order or layout marker is out of date and must be built again before signing; migration 0618. Every unsigned draft asks once to be built again after deploy. Still to check on the deployed case) · Report section 13 prints raw lines again: "T-07b - model claude-sonnet-4-6 - region anthropic-direct - prompt version 2026-11-01.1 - 505 calls" (N-003 fixed this for one task). Slice F.
- **FR-09** · WRONG · fixed `7348b1f3`, `e8656618` (a stored final check made with older wording or older pack rules is run again; migration 0619. Still to check on the deployed case) · The final check has a heading "Every item in report.yaml required_contents is addressed". Slice F.
- **FR-10** · WRONG · fixed `15d6aeab`, `3619b9a4` · Report preview is stale: "What I reviewed" was marked Done but read "Nothing cited" until "Build it again"; "Read the wording" did nothing on two clicks; the "Appendices:" line omits "What I reviewed". Slice F.
- **FR-11** · WRONG · closed (default taken: no change; decision 0048 allows the search name and the expert's own words before the read, and the unchosen words came from FR-02, fixed) · The reading-order list shows the matched word (for example "weight loss") before the page is read, including words the expert never chose. Check against rule 3 and decision 0048; if the list may show a reason before reading, it may show only words the expert chose. Slice B.
- **FR-12** · WRONG · fixed `a916e264` (0048 keeps the must-read entries apart, so they are listed again on purpose; the screen now shows the total and says so) · The six groups sum to 3,663 but the appendix says 2,706 entries: the 957 must-read entries are counted again inside other groups, and nothing says so. Show the total and count each entry once. Slice B.
- **FR-13** · WRONG · fixed `a916e264`, `148cecb8`, `3619b9a4`, `35393886`, `dee8991f` · Wording that implies the computer judged relevance: "so the ones that matter come first" (Issues), "Always worth reading" (group name), "the records that did not match my issues" (appendix 15.7). Say what was done ("entries our searches picked up come first"). Slices C, B, F.

### 14.3 ROUGH

- **FR-14** · ROUGH · fixed `a916e264` · Only three searches are listed on screen; the codes search and the AI read appear only in the appendix, as "switched off". Slice B.
- **FR-15** · ROUGH · fixed `a916e264`, `9ba54516` (Issues and the dates are in the Steps menu from every step; left: "Start reading" on the bundle screen opens the reading order, whose own button is also "Start reading", a wording choice for the founder) · The feature is hard to find: the period sits on "Issues in this case" behind a switch and "Continue", not in the Steps menu; "Your reading order" is a small text link in the reader's side panel; "Start reading" opens page 27 in page order. With the switch on, the reading order is the Read step's first screen. Slices B, C, foundation.
- **FR-16** · ROUGH · fixed `a916e264`, `148cecb8`, `15d6aeab`, `dee8991f`, `2d6e99b6`, `224dfe52`, `4ba3539e`, `38efbd99` ("piles" in the address is left) · One thing, several names: "The dates you will read in full", "Must read in full", "Read these in full", "must-read period" (the core); "piles" (sources on the bundle screen, reading groups in the address); "spot-check" on the final check means a colleague checking 10 facts; "I've read this page" and "I've read this". One name each, in the glossary. Slices B, C, F.
- **FR-17** · ROUGH · fixed `d2da6881`, `8622ec04`, `1403d317`, `f4e7b889`, `ce34b7ac` (the dates card says how many entries must be read in full before Confirm) · The core is not smaller than the bundle: a seven-month period gave 957 must-read entries on 900 pages, 518 of them for "no date"; a 76-year period saved with no comment. Show the must-read count before confirming. Slice C.
- **FR-18** · ROUGH · fixed `4673a058`, `0c387388`, `7805942c`, `b7dbb269`, `57865960` (Confirm says how the must-read number changed; the sort wait says since when; the reading order says what moved after a new sort and stays on screen, marked as being updated, while the same focus is sorted again) · Saves and re-sorts are silent: "Save these dates" only greys out; after a period change the core went from 957 to 949 with no note of what moved; the sort wait says "Still running" with no idea of how long. Slices C, B.
- **FR-19** · ROUGH · fixed `4673a058` · Three competing buttons on Issues ("Save these dates", "Save the date", "Confirm issues"). One confirm that saves everything. Slice C.
- **FR-20** · ROUGH · fixed `a916e264` · "Not read yet" and "You've read this" are the same green. Slice B.
- **FR-21** · ROUGH · fixed `5f41a116` · Issues: "We're still reading the letter" showed above four issues and a fifth appeared; one error message covers a reversed period and a future date, and focus always goes to "First day"; ticking "2WW" did not register on one click. Slice C.
- **FR-22** · ROUGH · fixed `05dd5b2d`, `ad76f714`, `80a119fd`, `de37d70c` (stored repeats are withdrawn, never deleted: migrations 0161, 0162; a fact that anything refers to is spared, so a few pages can still list one twice; reading a page again still adds a suggestion beside a verified fact, which existing tests require; page 129 still to check on the deployed case) · Reader: after reading, the panel says words that match "weight loss, weight loss"; "Phone consultation · 9 February 2023" is listed twice beside page 129. Slice B.
- **FR-23** · ROUGH · closed (already so; tests added `7128bc2a`, `10154601`) · The final check flags "obviously negligent" as one-sided; confirm no replacement wording is ever offered (rule 1) with a test. Slice F.

### 14.4 Decisions wanted, and not tested

- **FR-24** · ROUGH · closed (default taken: leave) · Percentages in the Steps bar ("Read 6%", "Understand 49%") beside "4 of 4". Foundation.
- **FR-25** · ROUGH · fixed `2359c500` (ring removed; the list and the counts in words stay) · The 17-of-25 ring on the final check. Slice F.
- **FR-26** · fixed `cba1726e`, `7805942c` (an entry says "Moved up by <search>", and after a new sort the order says how many entries moved earlier and later) · No screen shows an entry's place before and after a search, so "searches only move entries up" could not be seen; covered only by server tests.
- Not tested: the spot check; clearing the signing block; a failed search; the appendix after a period change; two tabs on one case; 200% zoom; a 390 px window; keyboard beyond six controls; Sign and send; the Court step.

### 14.5 Review of the reader fixes (correctness on the strongest model, and quality, 24 Dec)

- **R8-01** · WRONG · fixed `ff7b3aa3` · caused by `a916e264` · While a sort is running, failed or idle the list comes back empty, so "Next entry" says "You've read every entry in your reading order" with must-read entries unread. `C/reader/nextEntry.ts:29-57`. Slice B.
- **R8-02** · WRONG · fixed `48ecd537` · caused by `c5a9b1c8` · The Steps bar cannot finish: the reader no longer counts confirmed copies and replaced pages as left to read, the step meter still does (890 of 900, nothing leads to the 10). `A/core/step_progress.py:37-42`. Foundation.
- **R8-03** · WRONG · fixed `ff7b3aa3` · caused by `a916e264` · `/read` now opens the reading order; if the list fails to load only the retry shows, with no "Show all in page order", so the Read step reaches no page. `C/reader/Piles.tsx:352`. Slice B.
- **R8-04** · WRONG · fixed `f06a11e9`, `ff7b3aa3` (new `GET /v1/cases/{case_id}/entries/next`; client types to regenerate) · caused by `a916e264` · The browser chooses the next entry (order of core, raised, rest; whole lists of 500 downloaded), against rule 4; a re-sort between parts can skip entries. Wants a server "next unread entry". `C/reader/nextEntry.ts`. Slice B.
- **R8-05** · ROUGH · fixed `b9dc934a` (pipeline's own queries in `F/pipeline/focus_repo.py` still to check) · older than these commits · Confirmed copies and replaced pages stay in the reading order and the core count and are offered as the next entry, while signing skips them. `A/core/contracts/focus.py:683,722`. Foundation.
- **R8-06** · ROUGH · fixed `ff7b3aa3` · caused by `a916e264` · After reading an entry opened from the spot check, "Next entry" leaves the check. `C/reader/Reader.tsx:1225`. Slice B.
- **R8-07** · ROUGH · fixed `ff7b3aa3` · J and the right arrow still go to the next bundle page for an entry opened from the reading order (FR-06 fixed for the button only). `C/reader/Reader.tsx:733`. Slice B.
- **R8-08** · ROUGH · fixed `f06a11e9`, `5ce112d9`, `ff7b3aa3` (also found: the "Not read yet" colour used a token that did not exist, so it had never applied) · Quality notes: two definitions of "set aside" in `F/reader/repo.py:29-32`; a test that reads `reader.css` as text; "Read first" hard-coded in `piles.total_core`; a guard around a wrong generated type for `waiting_words`; three copies of a test helper. Slice B.

### 14.6 Review of the setup and report fixes (correctness on the strongest model, 24 Dec)

- **R9-01** · WRONG · fixed `325fd61d` · caused by `5f41a116` · A tick that fails after a quick untick leaves the box showing the old state while the server holds the other; Confirm then records a word shown as unticked. `C/setup/useTicks.ts:44`. Slice C.
- **R9-02** · WRONG · fixed `40a2e5f3`, `325fd61d` (the fingerprint is still optional on Confirm until the client is regenerated) · Confirm does not say what the expert saw: an issue added by the letter job after the last load, or dates and words saved in another tab, are confirmed unseen. Wants a fingerprint sent back with Confirm. `F/setup/routes_focus.py:735,760`. Slice C.
- **R9-03** · WRONG · fixed `40a2e5f3` · caused by `d13fa3e8` · Migration 0384 would untick a pack word the expert typed in a spot check after it had been ticked for them (no audit row). `supabase/migrations/0384_setup_focus_words_nobody_ticked.sql:9`. Slice C.
- **R9-04** · WRONG · fixed `40a2e5f3`, `325fd61d`, `6412da14`, `04a894ca`, `4ba3539e`, `048e8aa9`, `9f342e3c` (the reading order and the final check say so, and signing waits for a new confirm) · caused by `d13fa3e8` · After 0384 runs, sorting and the report still use the old words until the expert confirms again, and only Issues hints at it. Slices C, B, F.
- **R9-05** · ROUGH · fixed `40a2e5f3` · `chosen` is taken from the word's origin, so typing a word that was already a suggestion records "ticked". `F/setup/routes_focus.py:373`. Slice C.
- **R9-06** · ROUGH · fixed `325fd61d` · caused by `4673a058` · Confirm ignores an open wording edit or a half-typed word and says "Saved"; date fields stay editable during Confirm. `C/setup/Issues.tsx:75`, `C/setup/ReadingDates.tsx:36`. Slice C.
- **R9-07** · WRONG · fixed `9cd77d76` · older than these commits · Signing does not re-check that every "thing to look at" is decided, so a finding added after the final check passed does not stop signing. `F/report/routes_sign.py:166-175`. Slice F.
- **R9-08** · WRONG · fixed `bd052242` · Pages read only from entries are still counted as plain reads in the methodology ("Pages read: 3 / 3") and the core line. `F/report/assemble.py:763`. Slice F.
- **R9-09** · ROUGH · fixed `9cd77d76` · caused by `861bd0f8` · A re-sort that swaps unread must-read pages but keeps the counts leaves old "Fix it" links showing as current (signing stays blocked). `F/report/checks.py:345`. Slice F.

### 14.7 Review of the pipeline and second foundation fixes (correctness on the strongest model, and quality, 24 Dec)

- **R10-01** · WRONG · fixed `75d435b7` · caused by `d2fe5ee2` · A search carried forward from an earlier sort could change from "partial" to "ran" after a page was set aside, though one entry was never searched. `F/pipeline/focus_job.py:309`. Slice A.
- **R10-02** · WRONG · fixed `75d435b7`, `8ad653e0`, `5b88834d`, `2b5e18fa`, `7020dc9a` (a decision on a copy, a set-aside, a bring-back or a clearer copy queues a new sort; a search's status is true for pages set aside, migration 0158; known limit in `docs/slices/A-pipeline.md`: another case on the same bundle, or a case whose focus was off at the time, is not sorted again) · caused by `d2fe5ee2` · Undoing a copy after the sort could leave the report saying a search "ran" over an entry it never looked at. `F/pipeline/focus_job.py:189`. Slice A.
- **R10-03** · ROUGH · fixed `0be629e7` · When the same page is asked twice, the answer with more facts won on a count that included repeats, so one fact listed three times could beat two different facts. `F/pipeline/service.py:1303`. Slice A.
- **R10-04** · ROUGH · fixed `1097477b`, `38efbd99` · The set-aside tests ran against a function only tests called; they now run against what the screens read, and the queue rule has a test through the job. Slice A.
- **R10-05** · WRONG · fixed `ce34b7ac` · caused by `8622ec04` · A team owner or admin with no role on the case was told "0 entries to read in full" instead of being refused. `A/core/contracts/focus.py:774`. Foundation.
- **R10-06** · WRONG · fixed `f0086329` · older than these commits · An entry the date repair dated again after the expert confirmed was not sorted again, so it could be left out of the must-read group and signing could pass with it unread. `F/pipeline/service.py:2100`. Slice A.
- **R10-07** · ROUGH · fixed `949de389` · Confirming unchanged issues and dates after the packs had moved on made no new version and no new sort, so the must-read group could be smaller than the count shown. `F/setup/routes_focus.py`. Slice C.
- **R10-08** · ROUGH · fixed `ce34b7ac` · The count before confirming left out pages whose entries could not be listed, which must also be read in full. Foundation, slice C.

- **R10-09** · WRONG · fixed `fb612fd0`, `9f342e3c` · caused by `048e8aa9` · Removing an issue without confirming hid the "words unticked" row and let signing through, with the sealed report still naming that issue and its words. `F/report/checks.py:326`. Foundation, slice F.
- **R10-10** · WRONG · fixed `39f88da9`, `1ef4fb11` · caused by `75d435b7` · The report's sentence for a search that ran in part did not add up when the missed entry was on a page set aside, and could claim counts for pages set aside after the sort. `F/report/words.py:138`. Slice F.
- **R10-11** · ROUGH · fixed `63d05a9b` · caused by `949de389` · After a pack update the issues screen said everything was confirmed though a new confirm was needed. `F/setup/routes_focus.py`. Slice C.
- **R10-12** · ROUGH · fixed `bf917cc3` · The count on the dates card went stale when a job finished while the screen was open. `C/setup/CoreCount.tsx:47`. Slice C.
- **R10-13** · WRONG · fixed `482a51d6`, `6b8583f8`, `8aefd660`, `b2514dc1`, `5e84f963`, `82c9c7c3` (using a check's words needs the `seen` fingerprint, 409 `focus_changed` otherwise; the check screen shows what is waiting; the fingerprint also covers pack releases and searches) · In the check of entries with no link found, "apply words" also confirms every other waiting change to the issues (issues added or removed, words ticked, the dates) without the expert having seen them, and leaves the "words unticked" notice up afterwards. Smallest fix: the route takes the `seen` fingerprint and the check screen shows what is waiting. `F/reader/focus_routes.py` (`add_focus_words`). Slices B, C.
- **R10-14** · ROUGH · fixed `8ad653e0`, `5b88834d` (sorted again, only when the page's place changes; the last finished order stays on screen meanwhile, `6a138c3e`, `57865960`) · A decision on a copy (confirm or undo) queues no new sort, so a search's "looked at" numbers can be out of date until the next sort; the report now says "when the records were last sorted". Founder to decide whether to sort again (the reading order falls back to page order while it runs). Slice A.
- **R10-15** · ROUGH · closed (does not reproduce: test `3b75657a` shows a repair queues one sort) · Each page the date repair changes queues its own sort, so a long repair can run several sorts back to back. `F/pipeline/service.py:2110`. Slice A.
- **R10-16** · ROUGH · fixed `ecf4d869` · If a pack release moves a ticked word to another topic, Issues says "You have changes that are not confirmed yet" though the expert changed nothing. `F/setup/routes_focus.py:360-375`. Slice C.
- **R10-17** · ROUGH · partly fixed `2360b3e0`, `b317cc13`, `b2514dc1`, `665ebf04` (shared `undecided_finding_ids`; `seen` required on Confirm; HTML mock-ups updated. Left: the pictures in `docs/design/images/` are exported from the private canvas and were not redrawn) · No shared reader for undecided "things to look at"; the report keeps its own (`F/report/checks.py`). Needs a contract agreed with slice D. The `seen` fingerprint on Confirm is still optional. The pictures in `docs/design/images/` were not redrawn.

### 14.8 Second pass on what was left, and its reviews (correctness on the strongest model, 24 Dec, branch `fix/focus-audit-pending`)

- **R11-01** · WRONG · fixed `b6242bb5`, `1eb4966e`, `2fecc237` · older than these commits · A second main report could be signed, and served, after the first was served (an older draft stayed a draft; two versions signed before serving could both be served). Rule 8. `F/report/routes_sign.py`, `F/report/routes_serve.py`. Slice F.
- **R11-02** · WRONG · fixed `5b88834d` · caused by `8ad653e0` · The new sort was queued before the audit row, the opposite lock order to setup's Confirm, so the two could deadlock. `F/pipeline/router.py`. Slice A.
- **R11-03** · WRONG · fixed `dcc710ed`, `00fe819f` · caused by `8ad653e0` · Every new sort asked the paid AI read again about each entry it had no answer for. Now two answers at most per entry and focus version (migration 0159); a failure before the model answered uses no try. Slice A.
- **R11-04** · WRONG · fixed `6a138c3e`, `3f6d4d1f`, `57865960`, `a5853b52` · caused by `8ad653e0` · One click on a copy emptied the reading order until the new sort ended. The last finished order now stays, marked as being updated, with entries not sorted yet listed. Slices 0, B.
- **R11-05** · WRONG · fixed `57865960` · caused by `0c387388` · With every issue removed, "use these words" after a check failed with "Something went wrong" on every try. It now says to add an issue first, with the link. Slice B.
- **R11-06** · ROUGH · fixed `7020dc9a`, `4f92134a` · A passing failure of the meaning search in a new sort of the same focus replaced a good record with "failed" (migration 0160). Slice A.
- **R11-07** · ROUGH · fixed `e8656618`, `4cc443a2`, `1ad52760`, `beb1aa42` · caused by `7348b1f3` · The out-of-date marker missed pack rule changes and date order, and asked to build a served report again; a test now fails if the printed report changes without the marker. Slice F.
- **R11-08** · ROUGH · open · If a further sort of the same focus fails, the reading order drops to page order although an earlier finished order exists (F132). Needs a contract change. Slices 0, B.
- **R11-09** · ROUGH · open · `app.accessible_case_ids` took about 158 ms for a person on one case in a test database of about 700 cases; row-level security runs it on case reads. Measured once, not investigated. Foundation.
- **R11-10** · ROUGH · open · The marker test for the printed report does not cover picture layout, the PDF or the "What I reviewed" appendix; a change there needs `BUILD_FORMAT` raised by hand. `F/report/assemble.py:61`. Slice F.
- **R11-11** · needs-staging · Migrations 0158 to 0164, 0618 and 0619 must be applied on deploy. 0162 scans every stored fact for repeats: run it at a quiet time (a comment added on a repeat while its last statement runs can be missed). After deploy anyone with the Issues screen open gets one "lists have been updated" notice, and every unsigned draft asks once to be built again.
- **R11-12** · WRONG · fixed `2d7b7067`, `a86b17cb`, `141a8a21`, `9adc7115` · older than these commits · Two AI reads running at once could each pay for the same entry, and a call that timed out was sent again on every sort with no limit. A try is now counted before the model is asked (migration 0164) and given back only when the request never reached the model. Slice A.
- **R11-13** · WRONG · fixed `0faf1daa` · caused by `1eb4966e` · Two serves that waited behind a signature could both serve a main report. Sign and serve now hold the case's versions in one order and read them afresh. Slice F.
- **R11-14** · ROUGH · fixed `704e7b1e`, `2e6cb835` · 0161 waited for its lock with no limit and checked every row under it; 0162 could withdraw a repeat that someone had just commented on. 0161 now gives up after 3 seconds and 0163 checks the rows apart. Slice A.
- **R11-15** · ROUGH · open · No database rule stops two served main reports in one case (the route does). An index needs the foundation, close and trial test seeds changed and the deployed data checked first. Slices 0, F.
- **R11-16** · ROUGH · open · An entry whose AI read ended without an answer, with a try left, waits for the next sort when that sort queued a read of its own; a read killed by its time limit queues no further read. The run shows as partly done, never as complete. Slice A.
- **R11-17** · ROUGH · open · A timeout followed by "model unavailable" inside one call gives the try back, because the AI kit reports only the last reason. Needs a kit change. Foundation.
- **R11-18** · WRONG · open · Pages whose processing never finished are in neither figure of "no facts listed" (not read properly, nothing to list). The bundle screen counts them apart as pages not read yet (`unread_page_numbers`); the report's "What I reviewed" does not mention them, and a processing job that failed for good does not block signing. `F/report/scope_unread.py`, `F/pipeline/repo.py:668`. Slice F.
- **R11-19** · ROUGH · open · When two cases share one bundle, the bundle screen's pages with no facts leave out a page that has a fact in the person's other case; the report counts its own case only. `no_fact_pages` needs the `case_id` filter. `F/pipeline/repo.py:684`. Slice A.

## Sessions log

| Date | Session | Rows | Commit |
|---|---|---|---|
| 22 Dec 2026 | Rows recorded from both passes | U-001 to U-081 | `68e1cb50` |
| 22 Dec 2026 | Batch 1: profile, new case, case details, reader, opinion, points against | U-001 to U-006, U-018 to U-022, U-028, U-033 to U-037, U-047 to U-051, U-054, U-059, U-060, U-062, U-067, U-068, U-070, U-072 to U-074 | `afa44038`..`53233303` |
| 22 Dec 2026 | Batch 2: report, bundle, timeline, court, trial, close, organisations | U-007 to U-015, U-023 to U-026, U-031, U-052, U-053, U-055 to U-057, U-063 to U-066, U-069, U-075 to U-077, U-080 | `184c8cd1`..`35b193b3` |
| 23 Dec 2026 | Batch 3: Today, account, shared patterns, copy | U-016, U-017, U-027, U-030, U-032, U-039 to U-046, U-058, U-061, U-071, U-078, U-079, U-081, copy | `693de332`..`5316887b` |
| 23 Dec 2026 | Full API run (14,541 passed): two foundation tests brought in line with decisions 0042 and U-003, setup answers re-recorded | R-15, R-16 | `4e067602`, `d6a9e295` |
| 23 Dec 2026 | Correctness review (strongest model) and quality review of the whole range, fixes by each owner | R-01 to R-14 | `31ec571d`..`babbb810` |
| 23 Dec 2026 | Re-audit of the deployed cell, two browser sessions: rows recorded, old rows re-marked | N-001 to N-051, A-01 to A-20, 33 U rows | this commit |
| 23 Dec 2026 | Re-audit batch 1, lanes back so far: pipeline, setup, reader, timeline, opinion. Route tests not run locally (no local sign-in service); not yet reviewed | N-001 (part), N-005 to N-007, N-009, N-011 to N-016, N-019 to N-022, N-032, N-033, N-037, N-040 to N-042, U-007 | `4711dce4`..`795ea33b` |
| 23 Dec 2026 | Re-audit batch 2: questions, step counts, menus, code box, mistyped address, empty case. Purge-guard failure found to be a shared-database flake. Route tests still not run locally | N-004, N-008, N-010, N-017, N-025, N-028, N-035, U-050, U-060; part of N-001, N-027, N-044, N-047 | `30c7771e`..`83848b89` |
| 23 Dec 2026 | Correctness review (strongest model) and quality review of the re-audit range: 4 important, the rest small; each sent back to its owner | R2-01 to R2-14 | read at `83848b89` |
| 23 Dec 2026 | Review fixes from report, setup and foundation; shared pieces for dates, email, page links and notes. The server tests for the review fixes have not had a full green run (shared test database, no local sign-in service) | N-002, N-003, N-038, N-044, R2-01, R2-04, R2-05, R2-13, R2-14 fixed; N-039, R2-02, R2-03 partly | `bb5ba876` |
| 23 Dec 2026 | Caused by `c1b7074d`: after-serving tests that serve by email with no instructing party now fail; sent to the after-serving owner as a test-setup repair | R2-04 follow-up | open |
| 23 Dec 2026 | Bundle step batch: sent note kept, old dates put right (migration 0152), one ready notice (0153), case home. The client types need regenerating for the opened request | R2-06, N-005, N-030, N-051, A-17 fixed; A-06, N-033, R2-09, R2-10, R2-12 partly | `b835cc14` |
| 23 Dec 2026 | After serving: test setup repaired after the sign fix (`bfdc4166`), nothing-served states, build lock shared with the supplementary report. Route tests not run locally | R-14 fixed; A-16 closed; N-046, U-056 partly | `e5692130` |
| 23 Dec 2026 | Reader batch: narrow windows, shared date rule and shared pieces, fact cards. `PageDetail` gained `received_day`, so the client types need regenerating | A-10, U-068, R2-09 fixed; U-002, N-027, A-09, R2-12 partly | `fa27f5c7` |
| 23 Dec 2026 | Opinion, team settings, close, trial, bundle leftovers, timeline and report batches back. Decisions recorded on the rows. Route tests still not run locally | N-015, A-04, A-12, A-20, A-06, A-11, N-024, N-033, N-034, N-043, N-045, N-047, R-12, R2-07, R2-08, R2-10, U-026, U-038, U-056, U-062, U-064, U-075, U-077 fixed; N-036, N-041, N-046, A-13 to A-15, R2-11 partly | `cebfc5ee`..`0a3f9d28` |
| 23 Dec 2026 | Correctness (strongest model) and quality review of the finished lanes: 2 important, 3 small, 13 quality notes; sent back to owners | R3-01 to R3-05 | read at `43b258c2` |
| 23 Dec 2026 | Third review (report, timeline, set-up) and its first fixes; write, bundle, reader, close, trial, after-serving and shared-screen follow-ups. A usage limit paused five lanes for about two hours. Route tests still not run locally | R3-01 to R3-05, R4-01, R4-05, R4-07, R4-08, R4-10, R4-12 fixed; R4-11 partly | `5832db14`..`835a1da5` |
| 23 Dec 2026 | Correctness review (strongest model) of the shared-screens and core range: 1 blocking, 3 wrong, 3 small; sent to the foundation owner | R5-01 to R5-07 | read at `b965c155` |
| 23 Dec 2026 | Fourth-review fixes and last lanes: address rule, shared date reader, replacement case, account, trial served rule, timeline, one shared question-and-side picker, one build lock, report signing after late writing, printed court number and conflicts. Route tests still not run locally; final reviews and the full run still to do | R4-02 to R4-13, R5-01, R5-04 to R5-06, R5-08, R5-09, R-13, R2-02, R2-11, R2-12, A-13, A-14, N-031, N-039, N-050, U-065, U-079 fixed; R5-02, R5-03, R5-07 partly | `ffff226c`..`b45b59ad` |
| 23 Dec 2026 | Correctness (strongest model) and quality review of the late fixes: 1 blocking, 4 wrong or rough, 6 quality notes; sent to foundation, set-up and report | R6-01 to R6-06 | read at `b45b59ad` |
| 23 Dec 2026 | Fifth-review fixes: anchored address rule, date of birth never guessed, conflicts wording as declared, writing compared by hash at signing (migration 0617), age phrases in the pack, same-person warning, replacement request, client regenerated once. Full web run green (3,072 tests, type check, lint, build, spec check) | R6-01 to R6-07, R5-01 to R5-03, R5-07, R2-03 fixed | `5a9c19e7`..`1d4da67c` |
| 23 Dec 2026 | Pull request checks: lint and type fixes, then 88 server and 3 browser test failures. 72 were recorded answers out of step with the address rule (re-recorded offline, no live call); most others were tests behind decided changes; four real faults became rows. Local full server run 15,268 passed before the last fixes | R7-01 to R7-05 fixed; R7-06 open | `5a517507`..`b8725090` |
| 24 Dec 2026 | Focused review audit ("Mrs A", 900 pages): rows recorded | FR-01 to FR-26 | this commit |
| 24 Dec 2026 | Reader lane back: no-link group opens, way in to the spot check, next entry, counts, five searches, colours. Reader web 727 and reader server 791 passed on the owner's own database; rest of the web suite not verified | FR-01, FR-06, FR-07, FR-12, FR-14, FR-20 fixed; FR-05, FR-13, FR-15, FR-16, FR-22 partly | `19a73cc9`..`a916e264` |
| 24 Dec 2026 | Correctness (strongest model) and quality review of the reader fixes: 4 important, 3 small, 8 quality notes; sent to the reader and foundation owners | R8-01 to R8-08 | read at `a916e264` |
| 24 Dec 2026 | Setup, report and foundation lanes back; reader review fixes back. Each owner ran its own slice tests on its own database; the full suite has not been run | FR-02 to FR-05, FR-10, FR-13, FR-19, FR-21, R8-01 to R8-08 fixed; FR-15 to FR-18 partly; FR-08, FR-09 need a check of the deployment; FR-23 closed | `36081af5`..`dee8991f` |
| 24 Dec 2026 | Correctness review (strongest model) of the setup fixes and of the report's last two commits: no blocker, 5 wrong, 4 rough; sent to the setup and report owners | R9-01 to R9-09 | read at `dee8991f` |
| 24 Dec 2026 | Pipeline and second foundation lanes back; three more correctness reviews (strongest model) and one quality review; all important findings fixed by the owners. Client regenerated once (`9a80eb67`) and the hand-written types removed | R9-01 to R9-09, FR-15 to FR-17, R10-01 to R10-12 fixed; FR-22 partly; R10-13 to R10-17 open | each owner ran its own slice tests on its own database |
| 24 Dec 2026 | Full run on the finished tree at `1ef4fb11`, from an empty database (all 324 migrations, 0384 and 0385 included). API: 16,557 passed, 0 failed, 198 skipped (the 900-page bundle tests, the model-file tests, the live virus scanner and the Linux-only memory test did not run here). Web: 3,250 passed, 0 failed. Ruff, eslint, tsc and `check_spec.py` clean. Mypy found 3 typing errors in test files; fixed, and those three files were not run again after the typing fix. Playwright not run on the finished tree; nothing tried on a deployed case | none new | this commit |
| 25 Dec 2026 | Second pass on branch `fix/focus-audit-pending` (not pushed): setup, reader, pipeline, report and foundation lanes; six correctness reviews (strongest model), all important findings fixed by the owners. Full API run from an empty database at `c2614418` (333 migrations): 16,764 passed, 0 failed, 198 skipped (900-page bundle, model-file, live virus scanner and Linux-only tests did not run here); every test ran once; ruff, mypy, `check_spec.py` clean. Web at `a5853b52`: 3,294 passed, tsc and eslint clean, Playwright all passed (10 skipped). Pipeline area checked again after the last AI-read fixes. Nothing tried on a deployed case; design pictures not redrawn | FR-08, FR-09, FR-18, FR-22, FR-25, FR-26, R10-02, R10-13, R10-14, R10-16 fixed; R10-17 partly; R11-01 to R11-07, R11-12 to R11-14 fixed; R11-08 to R11-10, R11-15 to R11-17 open | `c61f8a3e`..`573a22b9` |
