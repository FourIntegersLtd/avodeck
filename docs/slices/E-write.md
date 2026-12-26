# Slice E: Write

Owner: Claude session, branch `slice/e-write` · Phase: MVP · Migrations 0500–0599

## Goal
For each question, the expert sees the facts for and against, notes what other reasonable clinicians might have done, compares witness statements with the records, and then writes or dictates their opinion. They insert verified facts as citations, and gentle warnings flag uncited facts, loaded language or points outside their expertise. The AI sorts and flags; it never writes a word of the opinion.

## Screens
- 14 Points against (`S14-PointsAgainst`): per question; facts by side, unused relevant facts, accounts that differ, range note
- 15 Your opinion (`S15-Opinion`): workspace with fact chips, guidance in force, points summary, dictation, lint warnings, view and provisional flag
- Today cards: registers "questions without an opinion" and "points against not yet considered"

## Endpoints (architecture 5.2)
- `GET /v1/cases/{id}/questions/{q_id}/points`; `POST /v1/cases/{id}/questions/{q_id}/points/suggest` → 202; `PATCH /v1/cases/{id}/points/{point_id}`
- `POST /v1/cases/{id}/points/from-fact` `{fact_id, question_id, side}` (`points_from_fact`, named expert): confirms the fact's link to the question and adds the point, 201; 409 already a point for that question; 422 naming the field. `GET .../points` and `.../workspace` also return `unlinked` (checked facts not on the question). `GET .../workspace` reports no check as passed while nothing is written. The opinion screen accepts `?q=<question id>&sentence=<lint sentence_index>`.
- `PUT /v1/cases/{id}/questions/{q_id}/range-note`
- `POST /v1/cases/{id}/witness-statements/{doc_id}/compare` → 202; `PATCH /v1/cases/{id}/witness-claims/{claim_id}`
- `GET /v1/cases/{id}/questions/{q_id}/workspace`
- `PUT /v1/cases/{id}/questions/{q_id}/opinion` (autosave; `body`, `citation_refs`, `clip_refs`, `view`, `provisional`)
- `POST /v1/cases/{id}/questions/{q_id}/opinion/lint`; `PATCH /v1/cases/{id}/lint-issues/{issue_id}`

## Tables owned
`points` (side: supports_claim / supports_clinician / neutral; labels from the pack), `range_notes`, `relevant_facts` (T-14b suggestions, dismissible), `witness_claims`, `witness_comparisons` (one per compare request), `opinions` (body, citation_refs, clip_refs, view, provisional, test_text), `lint_issues` (keyed by `opinion_id` here; F adds `paragraph_id` rows for the whole report).

## Citation rule (the heart of this slice)
A citation is a structured object `{fact_id, quote_verbatim, page_id}` stored in `citation_refs`, with a marker in `body`. The server accepts it only if:
1. the fact is in `citable_facts(case_id)` (verified, page read);
2. `quote_verbatim`, after normalisation, appears in the fact's cited words.

Otherwise it returns 422. The frontend only inserts chips; it never builds citation text.

## AI tasks (architecture 6.3)
| Task | Model | Input | Output | Check |
|---|---|---|---|---|
| T-14a Sort facts | Sonnet 5 | Question + verified fact IDs with text | `{fact_id, side, reason}` | Output IDs must be a subset of those supplied, else rejected; the expert moves or accepts |
| T-14b Relevant facts not yet used | bge-small → reranker → Sonnet 5 | Draft body + unused verified facts | `{fact_id, why_relevant}` | Shown as suggestions; dismissible |
| T-14c Conflicting accounts | Azure DI → Opus 5.5 | Witness statement text + retrieved verified facts | `claims[{text_verbatim, word_ids}]`, `verdicts[{claim_index, fact_ids, verdict}]` | Claims are exact substrings of the statement; both quotes shown side by side; the expert confirms |
| T-15a Lint | Regex first, then Sonnet 5 | One paragraph + its citation objects + expert specialty | `issues[{sentence_index, type: uncited_fact\|loaded_language\|outside_expertise, words}]` | Warnings only; never rewrites; dismiss with reason |
| T-DICT | Azure Speech | Audio | Transcript into `body` | Expert edits |

The loaded-language word list and opinion `view` options come from the case-type pack.

## Audit 14 changes (write)
- T-14c compares only statements on pages the named expert has read (status `waiting_to_be_read`, migration 0510); a claim is widened to whole sentence(s) of the statement; a verdict with no fact is `not_addressed`; `GET .../points` adds `comparisons` (one status per statement) and the screen says when a comparison was refused or is waiting.
- Lint: a check the model could not make is listed in `not_run` (lint, workspace and opinion responses) and shown as not run, never as passed; the state is kept in `opinion_lint_checks` (migration 0511), readable by everyone who may view the opinion, not in the audit trail. Slice F reads `lint_issues` directly and does not use `checks`.
- Lint and the points sort/compare routes allow 30 requests a minute per person (`common.limit_model_calls`).

## Check when you cite (flag `verify_at_cite`, off by default, decision 0039)
- `GET .../questions/{q}/workspace` also returns `suggested` (findings still only suggested, on pages the named expert has read and the asker has read; never rejected, unread, set-aside or "Please check" ones; marked `needs_check`; case-wide, at most 300) and `can_check` (the asker's `fact.verify`). Flag off: `suggested` is empty and nothing else changes. Code: `features/write/suggested.py`.
- The server rule is unchanged: citing a fact that is not verified or edited is 422 `not_citable`.
- S15 (`CheckAndCite.tsx`): a "Not checked yet" list opens "Check and cite" (value, page picture, the cited words). "Yes, this is right" calls the reader's `POST /facts/{id}/verify`, then saves the citation with the value the server returned; "Change the detail" sends `edit`; "Not right" sends `not_right`. Anyone without the duty sees the finding and a plain message, no button. Points (S14) has no cite action and is unchanged.
- S15 left column (`Lists.tsx`): the question's facts (always open, first 8), "Not checked yet" (open, first 5), "Clips" (closed), "Checked, not linked" (closed, first 5); each long list has "Show all N" / "Show fewer" and scrolls inside itself; all reset on another question. Headings show their count, 0 included; "Use for this question" opens the whole facts list and scrolls to the fact; a page with nothing unlinked says so.
- Suggested findings are not filtered by the question's links: `confirmed_links` only covers checked facts, so a question-linked offer needs a core contract change (foundation).

## Contracts
- **In:** `citable_facts()` and fact flags (B), confirmed questions (C), links and `available_at` (D), guidance in force (D endpoint), expert specialty (C). Stub with `stub_facts.py` (verified) until B lands.
- **Out:** `opinions` with validated citations, points and range notes per question (F builds the report and runs final checks such as "points against considered").
  - Through `core/contracts`: `opinions.latest_opinions()` (each question's latest opinion, opened, with its citations) and `citations.citation_problems()` (every saved citation re-checked, kept ones included: `missing`, `not_citable`, `changed_since_cited`). Write shares the `Citation` shape and helpers from `core/contracts/citations.py`.
- **Questions are never hard-deleted by app code:** opinions cascade from questions (0502) and opinion versions are append-only (0508), so only the case purge removes a question (guard `tests/guards/test_write_questions_never_deleted.py`).

## Acceptance tests (write first)
- [x] Citing a suggested, rejected or unread-page fact returns 422. Citing a verified fact whose quote is not in its words returns 422. A valid citation is stored and the marker round-trips.
- [x] T-14a output containing a fact ID that was not supplied is rejected and retried once. The recorded request contains only verified facts with identifiers stripped.
- [x] Moving a point between sides, accepting and removing are audited. Side labels come from the pack (the gb-eaw/general-practice packs show "supports the GP").
- [x] Facts flagged on screen 09 appear first under the question they're linked to.
- [x] T-14b suggests the planted unused fact (safety-netting entry on page 117) after a draft that ignores it.
- [x] T-14c on the synthetic witness statement finds the planted contradiction ("I was never told to come back" vs page 118 "review 3/52 if no better"). Claims are exact substrings, and the expert's decision is stored.
- [x] The regex lint flags a sentence with a date or number but no citation, and words from the pack's loaded-language list ("clearly negligent", "obviously"), in under 200 ms.
- [x] The AI lint flags a causation statement as `outside_expertise` for a general-practice expert (rule from the case-type pack).
- [x] Lint returns in under 2 s at p95 (recorded responses plus timing budget).
- [x] No lint response contains replacement text, and the lint schema has no free-prose field (core test).
- [x] Dismissing a lint issue requires a reason and is kept for the final check.
- [x] Autosave every 5 s and on blur. Two tabs editing the same opinion: the later save with a stale integer `version` (sent as the If-Match ETag) gets 412 `stale` with both versions (decision 2026-10-18).
- [x] The workspace returns verified facts linked to the question as chips, the guidance in force on the consultation date, and the points summary.
- [x] The guidance is that of the time the question is about (WRONG-014): every version in force across the confirmed period (the issues', else the case's), with the dates in the question's wording named beside it; else across the dates in the question, read by code in the pack's date order; else the days around the confirmed event. The date of one entry is the last resort and the screen says so. `guidance_dates` names the dates and their source; no AI is asked.
- [x] No slice code contains a clinician title, party or instructing-party word, or a fixed side or view list (core scan); the screens work unchanged with the fixture packs.
- [ ] Screens 14 and 15 pass Playwright + axe and match their canvas boards.

## Behaviour rules this slice must build (architecture 10, 5.4)

These came out of the behaviour audit and are in scope. Each bullet is an acceptance test to write first. Permissions come from `docs/spec/permissions.md`; scenarios from `docs/spec/scenarios.md`.

**Extra tables owned:** `opinion_versions`.

**Extra endpoints:** `GET /v1/cases/{id}/opinions/{opinion_id}/versions`, `POST /v1/cases/{id}/opinions/{opinion_id}/versions/{version_no}/restore`.

- [x] Every autosave makes a version; restoring creates a new version, never edits an old one
- [x] Two windows: the second save gets 412 and the keep-which prompt (S9)
- [x] Only the named expert can write opinions (403 for co-experts, supervisors and assistants)
- [x] Accepted points and witness claims become `stale` when an underlying fact changes (suggested and dismissed points keep their status, migration 0513); a point is accepted only while its fact is checked; facts are locked while a point or citation is written
- [x] Worker jobs build their services from the cell config without `configure()`: slice B's read log and flags, slice D's confirmed links, the overlay pack's guidance, party names and statement words through `core/contracts` (fix 2026-10-18)
- [x] Re-running the regex lint replaces only regex warnings; AI warnings stay while their words are still in the sentence
- [x] A citation whose `[n]` marker is gone gets 422 naming `[n]`; the screen drops orphaned references and stops retrying until the next change
- [x] A cited fact that changes, moves page or loses the quoted words marks the citation "changed since cited" (`changed_citations`, `stale`); the expert re-cites it as it is now; saved unchanged citations are accepted as they were
- [x] Comparing a document that is not a statement source type (pack `statement: true`) gets 422 `not_a_statement`; only statement pages go to T-14c
- [x] Known dates of birth go to `pii.strip` before every Claude call (none stored yet, so the port defaults to none)
- [x] `opinion_versions` is append-only in the database (AV409), except the case purge
- [x] Clips between paragraphs (migration 0512): `clip_refs` saved and restored with each version; `[[clip:n]]` alone on its line (typed or pasted markers are taken out by the editor, Windows line endings accepted); 409 `clip_markers` (first problem as `reason`/`marker`, all as `problems`) / `clip_unknown`; lint, word count and T-14b skip marker lines; `latest_opinions` returns `clip_refs` to slice F; S15 shows the clips tray and figures (`useWriteClips`, refetched when the tab or window comes back, no timer); Add to report needs no click first when S15 has the one text
- [x] Stale points can be kept; claims show the expert's verdict (else the suggested one) and a stale label

- [x] Board details that need server data (S14 and S15): `short_title` on `write-progress` (first clause of the question, 40 characters; derived in slice E, slice C can replace it); `question {number, short_title, kind, kind_label_key, para_ref}` on the points and workspace responses (the label key comes from the case type's question types; the screen falls back to the humanised kind); `range_note.dictated_on` (the day the note was first written, from `range_notes.created_at`, no new column); `sentence_start` / `sentence_end` on each lint warning, with the saved text shown read-only and the flagged sentence marked

## Rules that apply
1, 2, 4, 6, 7, 9, 11 from the root `AGENTS.md`.

## Out of scope
Report assembly and whole-report lint T-17 (F), changing opinions after serving (G, screen 21b), condition-and-prognosis writing (slice J).

## Answered, views and done (experience audit, N-015, N-016, N-037, N-041, N-042)
- Answered: words written and, where views are offered for the question, one chosen (`answering.py`); the screen says so.
- Views and legal test: per question type from the pack (`opinion_views`, `legal_test`) once a pack names them; none for a question outside the expert's expertise.
- Points are "sorted" only with a kept point on one of the two sides and none waiting.
- A cited fact shows as "(page N)"; the stored marker and citation are unchanged. Leaving a question saves first.

## Definition of done
Root checklist, plus: on staging the expert can write and cite opinions for all four synthetic questions, and every citation passes the server check.

## Check when you cite (decision 0039; planned, flag `verify_at_cite`)

Pull request 2 of the plan (reader web first, then this).
- Write API (`api/app/features/write/common.py`, `routes_workspace.py`): the cite candidates list also returns `suggested` facts on read pages, each marked `needs_check`. A fact on an unread page is never offered.
- Write web (`Opinion.tsx`, `Points.tsx`; mock-up `S15b-CheckAndCite`): a "Check and cite" dialog shows the value beside the page crop and its source words (reuse `GET /pages/{n}/words` and `/image`); confirming calls the existing `POST /facts/{id}/verify`, then cites. The server still returns `not_citable` for anything unverified (`write/citations.py`), unchanged.
- Tests: citing a suggested fact without verifying is still refused (422); verify then cite succeeds; a fact on an unread page is not offered. The guards are untouched.
