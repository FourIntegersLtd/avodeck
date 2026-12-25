# 0039 Focused review and checking a fact when it is cited

Date: 2026-11-16 · Status: accepted, built and merged with all flags off (PRs #323, #324, #326, #336 to #341); amended by ADR 0048 (2026-12-23) and on 2026-12-25 · Decided by: foundation-owner, approved by the founder · Builds on: ADR 0004 (the AI never writes opinion), ADR 0028 (records transcript), ADR 0034 (bundle split and role gates), architecture rules 1, 2 and 3 · Flags, all off by default: `verify_at_cite`, `focus_filter`, `focus_ai_terms`

**Context.** Experts have told us two things. They will not read every page of a 1,000 to 4,000 page bundle when the case turns on one or two issues, and they will not confirm every line the system found. The product today assumes both: the product paragraph in `AGENTS.md` and architecture section 1 say the expert reads every page and checks every suggestion, and the final check `all_pages_read` fails a report until every page is read. An expert who cannot honestly tick that box either stops using the product or ticks pages they did not read, which is the worse outcome for the court.

What we want instead: the expert confirms the issues in play (taken word for word from the instruction letter), the records are sorted against those issues with nothing hidden, each finding is checked at the moment the expert cites it, and the report says truthfully what was and was not read and how AI was used.

**What does not change.**
- Rule 1: the AI never writes opinion. The new tasks only return short search words.
- Rule 2: only `verified` facts can be cited, and the server checks the value against the cited words. A fact is now verified at the moment of citing instead of in a queue beforehand, by the same `POST /facts/{id}/verify` and the same check.
- Rule 3: `GET /cases/{id}/pages/{n}/facts` stays 423 until the page is recorded as read. A fact can only be cited from a page the expert has read. One "read" action on a sorted entry records each page of its span through the existing page read log (`page_reads`), so the gate and its guard tests are untouched.

**What changes.** The statement that the expert reads every page (`AGENTS.md` product paragraph; architecture section 1, 6.3 and 10). The final check `all_pages_read`: for a case with a confirmed focus version it is replaced by `review_scope_stated` and `spot_check_done`. A case without a focus version keeps `all_pages_read` exactly as it is.

## Options considered

| Option | Why rejected (or chosen) |
|---|---|
| **A. Keep requiring every page to be read.** | The experts will not do it for a 3,000-page bundle with one issue, so the box gets ticked without reading, or the product is not used. A rule everyone works around protects nobody. Kept only for cases with no confirmed focus version. |
| **B. Hide the pages that look irrelevant.** | A page the system hides is a page nobody reads, and one wrong hiding is a missed record in a legal case. It also makes the expert's report depend on what Avodeck chose to show. Nothing is ever hidden: page order and search stay one tap away. |
| **C. Ask the AI which pages are relevant and trust it.** | A review of screening studies reports that AI found 81.2 percent of relevant items when pooled, with a plausible range of 61.7 to 92.0 percent (corrected 2026-12-23, see Evidence). Those studies are of research abstracts, not medical records. Missing records on that scale is not acceptable as the only filter, and a model's yes or no on a page is a judgement we cannot show the expert the reason for. A model may only suggest search words (T-06c, below), never decide relevance. *ADR 0048 keeps the refusal to let AI leave a record out, and allows an AI read that can only move a record up.* |
| **D. Sorted piles with word lists and safety nets (chosen).** | The expert's own issues, in the letter's words, are widened by pack word lists (and optional AI-suggested words that the expert ticks) and matched against the OCR words, facts and page similarity. Every entry lands in a pile: match, possible, always shown, could not be read reliably, not matched. Each pile says why. The safeguards below cover what lists miss. |
| **E. Timeline first (read the timeline, open pages from it).** | The timeline is built from extracted facts, so it shows only what extraction found. A page the extractor missed, or an old single line that matters, never appears. It is a good way to read, not a way to decide what is not worth reading. The timeline stays as it is. |

## The decision

1. **Focused review.** The issues in play are taken verbatim from the instruction letter (cited word ids, checked by `letter.verify()` as questions are), confirmed or edited by the named expert, and widened into related words from a new optional specialty pack file `focus_topics.yaml` (topics with triggers, terms, abbreviations and fact kinds, plus `always_show` and `unreadable` rules). Optionally, behind `focus_ai_terms`, the model suggests extra search words for an issue the pack does not cover. Every record entry is scored against the confirmed set and put in one pile: **match**, **possible**, **always shown**, **could not be read reliably**, **not matched**. Page order and search remain. Re-scoring runs when the expert adds a word or confirms a new focus version.
2. **Check when you cite.** Findings appear as highlights after the page is read (rule 3 unchanged). A fact is verified at the moment the expert cites it, in a "Check and cite" dialog that shows the value beside the page crop and its source words. The OK, edit and not-right actions on the reading screen stay, but nothing queues or blocks. Unchecked facts on the timeline carry a visible "not checked" mark. `not_citable` from the server is unchanged for anything unverified.
3. **The report says what was reviewed.** A review-scope appendix (records read in full, records not opened, the issues and words used, the spot-check result) and an AI-use statement, with wording from the report's own words (`report/words.py`, i18n keys, no rule or party name in it), not the jurisdiction pack: the statements say what the expert did, which is the same wherever the case is.

## Safeguards

- **Always-shown categories.** The pack's `always_show` lists entry kinds and source types (for example the registration page, allergies, medication changes) and a window of days around the index event. These are in the "always shown" pile whatever the issues are.
- **An unreadable pile.** Pages with low OCR confidence, handwriting or no readable text go to "could not be read reliably" and link to the existing "Pages we couldn't read" flow. A page the computer could not read is never put in "not matched" because no word matched.
- **Abbreviations and misspellings in the lists.** Pack topics carry abbreviations (matched as whole tokens) and common misspellings; matching tolerates one edit for words of six letters or more. Clinical text retrieval is known to miss both.
- **Spot check of the not-matched pile.** *(Sample size superseded by ADR 0048: 100 entries or the whole pile, not five.)* The server draws a seeded random sample of entries from "not matched"; the named expert marks each relevant or not relevant. A "relevant" mark offers to add a word, which makes a new focus version and re-scores. The result goes into the report.
- **Review scope and AI statement in the report.** The report states what was read and what was not, so it makes no claim of complete review it cannot support.
- **An offline recall test as the go/no-go.** *(Superseded by ADR 0048: the 95 percent gate ran on hand-written rows and shows nothing about real records. It is replaced by planted hard cases that each search must raise, and no recall figure is claimed.)* A recorded evaluation (no live model) with planted hard cases (an abbreviation, a misspelling, a single old line, a handwritten page) requires at least 95 percent of the entries a clinician would call relevant to land outside "not matched". Below 90 percent after tuning, the filter is not built further and the misses are reported.

## Residual risks (stated, not solved)

- **Misses are reduced, not removed.** How many remain is not known: the 95 percent in the test above is not a measure of real records (ADR 0048). The safeguards lower that, none removes it.
- **A small spot check is a sense check, not proof.** A sample of the not-matched pile can show that the sorting is working badly; a clean sample does not show that nothing relevant is left, and an elusion sample on its own overstates recall. The report says "spot check done", not "nothing missed".
- **Sorting steers the reader.** Showing a machine's view before a person has formed their own raises how closely the person follows it. This is why the read-before-findings gate (rule 3) stays: facts and highlights appear only after the page is read, and the pile a page is in is only an order to read in.
- **Absence claims are safe only where the expert searched or read the period.** "The records contain no mention of X" must rest on a search or a read of the period. The report appendix lists what was and was not opened so that this can be seen. A check that warns on an absence claim over an unopened period is not part of this decision.
- **Unchecked facts must be visibly marked.** With check-when-you-cite, suggested facts exist beside checked ones on the timeline and lists. Each unchecked fact carries a "not checked" mark everywhere it is shown; it can never be cited without the dialog.

## How the AI word-list task sits with rules 1 and 2

T-06c (flag `focus_ai_terms`, off) asks the model for related search words for an issue the pack's topics do not cover.
- **Rule 1.** The output schema is a list of short terms. No prose, no reasons, no opinion, no conclusion about the case. The terms are words to search for, not statements about the patient.
- **Rule 7 and rule 6.** The input is the issue wording only (the verbatim text of one issue from the instruction letter), after identifier stripping. No record text, no names, no patient data is sent, and nothing is logged.
- **Rule 2.** A term is not a fact and is never cited. The expert ticks each suggested term (`focus_terms.status` suggested to accepted or removed); an unticked term is not used for sorting. If the model is unavailable, the pack's words and the expert's own are used.
- T-06b (the issues in play) is an extraction task like T-06: verbatim spans with word ids, rejected by `letter.verify()` if the words do not contain the text, and confirmed by the expert before use.

## Evidence

- **Corrected 2026-12-23.** This record first said that screening studies put AI recall at "roughly 76 to 83 percent". The cited article does not say that. It reports 81.2 percent pooled, with a plausible range of 61.7 to 92.0 percent: https://jmai.amegroups.org/article/view/10102/html. The figures 76 and 83 are rows for single studies in it, and the 83 percent row is an older language model (PubMedBERT), not a large language model. The second source, an ISPOR Europe 2025 poster, could not be found and is withdrawn. Sources: `reports/Focused records review evidence.md`.
- Showing AI output before an independent read increases following of the AI: https://arxiv.org/abs/2603.11821 and https://healthimaging.com/topics/health-it/enterprise-imaging/sequential-independent-decision-support-workflow-more-effective (the case for the blind read staying).
- Clinical text retrieval misses abbreviations and misspellings: https://arxiv.org/html/2502.06252v2 and https://medinform.jmir.org/2022/10/e39616.
- The Civil Justice Council's final report of 29 October 2026 recommends that experts declare AI use that influences the substance of a report. It is not yet in force: https://www.kennedyslaw.com/en/thought-leadership/article/2026/ai-and-court-documents-cjc-recommends-safeguards-for-evidence-and-legal-materials/
- Case commentary shows experts criticised for claiming a complete review of the records or for not asking for records they needed. We found no rule requiring every page to be read. This is our reading of the commentary, not legal advice: https://www.stewartslaw.com/news/the-perils-of-poor-expert-evidence-in-medical-negligence-cases/ and https://www.ewi.org.uk/News/what-happens-when-your-client-sues-you-for-your-expert-witness-report
- Ranked review with sampling of the unreviewed set is established in e-discovery, and elusion samples alone overstate recall: https://www.mondaq.com/unitedstates/new-technology/1736000/artificial-intelligence-in-e-discovery-tar-20-cal-and-the-new-fault-lines-of-esi-protocol-negotiation

## Consequences

- New tables, planned behind `focus_filter`: `focus_issues`, `focus_terms`, `focus_versions` (foundation migrations 0077 to 0079, filled by slice C), `entry_focus_scores` (slice A, 0148), `focus_spot_checks` (slice B, 0231). Match records hold term ids, page numbers and word ids, never text (rule 6). Architecture section 4 lists them marked planned.
- New pack file `focus_topics.yaml` (specialty layer), with launch content for `general-practice` and a fixture twin under `packs/_fixtures/`. Core code names no topic, drug or condition (rule 11).
- New endpoints (architecture 5.2), new tasks T-06b and T-06c (6.3), a `score_focus` job, and new final checks. Each is marked planned in the documents and lands in its own pull request.
- The `verify_at_cite` flag changes what the reader and writing screens show; with it off nothing changes. `focus_filter` and `focus_ai_terms` are separate so each can be tried on the founder database and switched on alone.
- Rollback is the flags. A case with a confirmed focus version keeps its version, scores and spot check rows if a flag is switched off; the report appendix is built from them.
- Deferred (see `docs/decisions/deferred.md`): importing drug classes and terms from dm+d or SNOMED instead of hand-curated pack lists; learning from the expert's relevant and not-relevant marks.
- Rules 1 to 11 hold. The intended-purpose statement is unchanged: sorting is a reading aid that orders records, hides nothing and gives no opinion (`docs/compliance/intended-purpose.md`).

## Amendment (2026-11-18): the expert chooses

The staff flag `focus_filter` stays the kill switch. Focused review is on for a case only if the flag is on for the case's named expert **and** the expert's choice resolves to on. The choice resolves as: the case's own choice if one was made (`app.focus_case_choices`, set by the named expert, read by anyone who can view the case content); otherwise the named expert's account default (`app.people.focus_review_default`, changed on Account and security); otherwise off. Foundation owns the storage and one read contract (`core/contracts/focus.on_for_case`, route dependency `require_focus_on`, web hook `useFocusOn(caseId)` fed by `GET /cases/{case_id}/focus-choice`). Switching a case off after a version was confirmed keeps every row; nothing is deleted and a served report stays locked. Rules 1 to 11 hold; the intended-purpose statement is unchanged.

*Superseded in part on 2026-12-25: the account default no longer reaches a case that already exists (below).*

## Amendment (2026-12-23): superseded in part by ADR 0048

ADR 0048 adds a must-read core with a period the expert sets, and five searches that can only move a record up, one of them an AI read. It replaces the 95 percent gate and the five-entry spot check, and widens this record's reading of rule 1 to allow that AI read within stated limits. The evidence and status above were corrected on the same day. Everything else here stands: nothing is hidden, facts wait until the page is read, facts are checked when cited, the expert chooses, and the flags are off.

## Amendment (2026-12-25): the choice is saved with the case

**Why.** The browser audit of 25 December 2026 (BLOCKS-002) found that flipping the account switch, whose label is "Focus on the issues in my new cases", changed every older case whose own switch had never been pressed. A report rebuilt after that lost "What I reviewed", with no warning. Focused review could also come on in an older case with none of the steps that the case's own switch takes (WRONG-009).

**What changes.** The choice is written on the case when the case is made, from the named expert's account default at that moment (migration 0092, a trigger on `app.cases`, so it holds for `POST /cases` and for a replacement case, which takes its new expert's default). After that only the case's own switch changes it. The resolution is now: the staff flag for the named expert **and** the choice saved on the case. After the migration every case has a row, so the account default no longer decides any case (the code still falls back to it for a case with no row, only so that code live a moment before the migration switches nothing off). A case whose named expert changes before serving keeps its own setting until the new expert presses the case's switch.

**Cases that existed.** The migration gives each case without a row its named expert's account default as it stood when the migration ran, which is what the case resolved to. The staff flag was not folded in: it stays the kill switch above the choice, so switching it off and on again brings every case back as it was. A case the expert had already moved by flipping the account switch before that day keeps its setting of that day: nothing records what it was before, and the case's own switch puts it right.

**What does not change.** Switching a case off with its own switch still takes the review-scope appendix out of the next build, as before. A served report stays locked.
