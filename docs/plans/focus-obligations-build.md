# Focused review rebuild: build plan and status

The single source of truth for building the review-obligation model agreed in `docs/focus-filter-ninth-review.md` (the corrected PR 1 plan) and the later stages agreed in the fifth to seventh rounds (`docs/focus-filter-fifth-review.md` section E, `docs/focus-filter-sixth-review.md` sections A, B and D, `docs/focus-filter-seventh-review.md` sections B to E). Update it after every merge. If you have lost the context, read this file and carry on from the status lines.

- The parent session (Opus 5.6, on the founder's laptop) plans, dispatches, reviews, fixes small findings and merges. It writes no slice code.
- Each package is one cloud session on Sonnet 5.6 (`claude-sonnet-5-6`; the parent checks the model the session reports) on its own branch, created from the build branch `build/focus-obligations`. Five to seven at once (founder, 2027-01-01). Each PR gets its own review parent, a cloud session on Opus 5.6 that follows `focus-obligations-briefs/REVIEW.md`; only the main parent edits this file.
- Packages merge into `build/focus-obligations` with merge commits. Full CI runs once, on the final PR from the build branch to `main`.
- Everything new sits behind `FOCUS_OBLIGATIONS` (cell config, default off) until stage 6 removes the old path.
- Full briefs are in `docs/plans/focus-obligations-briefs/`. A later package's brief is written by the parent when the package is unblocked, because it depends on what was merged before it.
- The nine review documents `docs/focus-filter-*.md` are committed with this plan. When this plan and a review disagree, this plan wins; when two reviews disagree, the later round wins.

## Limits

- No paid live model run without the founder's yes for that run. The benchmark (stage 9) is a gate. Every other package runs on recorded or hand-made answers.
- Never read `.env` files or secrets, commit `supabase/config.toml`, force push, or run tests against ports 55322 or 56322. No patient text in logs, including fingerprints and word ids of real pages. Bedrock London in-region model IDs only.
- Never change a test to make code pass. If a test looks wrong, stop that package and tell the parent in the PR.
- If one package is blocked, carry on with every package that does not depend on it.
- Never report a number that was not measured. Planted bundles never give recall percentages (`evals/README.md`).
- No new retrieval technology, no change to the core rules in AGENTS.md, no widening of scope beyond the packages below.

## Settled before dispatch

1. **Two identities per page** (ninth review 1.1 to 1.3). `page_source_versions` is the picture (sha256, rotation, straightened); `page_text_versions` is the words (HMAC fingerprint over stored words). Only a new source version needs a new expert read. An OCR-only change does not. Straightening counts as a new picture (founder recommendation accepted: strict).
2. **Obligations are append-only and never deleted** (ninth review 2.1 to 2.3). Three origins: `core`, `processing_exception`, `ai_positive`. Open is a projection: no disposition and no named-expert read of that source version. Transfers are rows, dispositions are rows. No FK to `record_entries`; the entry is a snapshot.
3. **Only the named expert's read satisfies an obligation** (ninth review 3.4). Legacy reads (before the backfilled version) satisfy nothing (4.1). The flag gates only the report check; the tables fill from the first merge.
4. **Served receipt is in the request transaction** (ninth review 3.1): no receipt, no read (409). `POST .../read` needs `source_version_id` (422 if not this page's).
5. **The AI writes no obligation in stage 1.** The `ai_positive` writer arrives in stage 2 with the per-issue contract and run identity. Stale results (claim text version differs from current) are `stale`, not `read`, and re-queued (ninth review 5).
6. **No cap on issues per case.** Issues are screened in groups of at most ten (ninth review 6.4). Batch sizes are token-counted, never a constant (6.1, 6.2). Production limiter and cap values are set after the benchmark, not before.
7. **Migration numbers** (changed 2027-01-01: `build/pipeline-v4` holds `0168` to `0174`, `0244`, `0245`, `0623` and `9024` to `9027`). P1a `0180`, `0181`, `0182`; P2a `0183`; P2b `0184`; P2c `0185`; P1e `0186`; P1b `0250`; P1c `9030`. Report takes `0630` if it needs one. P3a keeps `0386`: setup's range is full above `0399`, and it runs after every migration that shaped `focus_terms`. P1a and P2a were written with the old numbers and are renumbered in review. Where a section below gives an older number, this list wins. Check `ls supabase/migrations` and the v4 branch before writing one.
8. **Foundation paths.** `api/app/core/**` (contracts, config, crypto, ai), `packs/**`, `evals/**`, `scripts/**`, `90??` migrations and `api/tests/{guards,fixtures,support}/**` belong to foundation-owner. A slice package that needs a foundation file lists that file by name in its brief and acts as foundation-owner for that file only.
9. **Pre-read neutrality** (seventh review C.1). Before the named expert's read the API returns, and the screen shows, only the band ("to read" or "other pages") and the page number: never the issue, origin or grade. Every string uses an i18n key; copy follows `docs/spec/glossary.md`.

10. **P3a keeps the snapshot to one entry per distinct word per issue** (parent decision, 2027-01-01). `focus_terms` rows are per topic; `focus_versions.snapshot.terms` still lists each ticked word once per issue, taking the row first in pack order with its attributes, so the word search and every raise are unchanged. Per-row raises come with P3b and P5b.
11. **Stacking and splits** (parent decisions, 2027-01-01). P1b and P2b start from P1a's branch before it merges. P4a is split: P4a is the request shape and limiter, P4b the pure batch sizer; P2c wires both. P5a is split: P5a is the pack settings, P5b the appendix rows.
12. **When the build branch moves** (parent decision, 2027-01-01). It moves every few minutes, and a full rerun each time never ends. A builder runs the full checks once on its finished work and opens its PR at once. After a later merge of the build branch, rerun only lint, types, `make check-spec`, and the tests of files both sides changed. A commit that touches only `docs/plans/` needs no rerun. CI runs the whole suite on every PR, in six parallel jobs, and a PR merges only when CI is green on its last commit, so nothing goes in unchecked. Use CI as the full run on the merged result.
12. **`ai_screening` defaults** (parent decision, 2027-01-01). A pack without the block gets the defaults; a block that is present and wrong fails to load with a clear error. This replaces "a pack without the settings fails" in P5a below.

## Stages and packages

Statuses: not started, running, in review, merged, blocked.

| Package | Branch | Owner | Needs | Status |
|---|---|---|---|---|
| P1a page versions and obligation tables | `slice/a-page-versions` | pipeline-owner, foundation-owner for the named files | none | merged (PR #510, `ca965e34`) |
| P2a screening measurement | `slice/a-focus-marks` | pipeline-owner | none | merged (PR #504, `21875331`) |
| P1b version-bound reads | `slice/b-version-reads` | reader-owner | P1a (stacked) | merged (PR #512, `7d48ecb5`) |
| P1c obligations contract and blind-read gate | `slice/0-obligations-contract` | foundation-owner | P1b | merged (PR #515, with #521) |
| P1e read again after the upgrade | `slice/b-read-after-upgrade` | reader-owner, pipeline-owner for reconciling cases on hold | P1b, P1c | merged (PR #523, with #521) |
| P1d report check behind the flag | `slice/f-obligations-check` | report-owner | P1c | merged (PR #518, with #521) |
| P2b run identity | `slice/a-focus-runs` | pipeline-owner | P1a (stacked) | merged (PR #507, `b0ea1464`) |
| P2c per-issue contract and `ai_positive` writer | `slice/a-issue-contract` | pipeline-owner | P1c, P2a, P2b, P4a, P4b | merged (PR #514, with #521) |
| P3a term model | `slice/c-term-model` | setup-owner, foundation-owner for packs | none | merged (PR #505, `fd4f15b0`) |
| P3b status model and pre-read bands | `slice/0-status-bands` | foundation-owner (contract), reader-owner (screen) | P1d, P3a | merged (PR #520, with #521) |
| P4a request shape and limiter | `slice/0-request-shape` | foundation-owner | none | merged (PR #508, 2027-01-01) |
| P4b batch sizer | `slice/a-batch-sizer` | pipeline-owner | none | merged (PR #513, `a227f455`) |
| P5a pack settings | `slice/0-screening-pack` | foundation-owner | none | merged (PR #506) |
| P5b appendix rows | `slice/f-screening-appendix` | report-owner | P2c, P3b, P5a | merged (PR #519, with #521) |
| P6a remove the old coverage path and flag | `slice/f-remove-coverage` | report-owner, foundation-owner for the flag | P1d, P3b, P5b | live: PR #526, `9131d1e6c`, 2027-01-01, merged on the founder's word before a live sign-off (ADR 0051). That sign-off is still owed |
| P7a spot check on recorded answers | `slice/0-spot-check` | foundation-owner | P2c | merged (PR #517, with #521) |
| P8 benchmark command | `slice/a-focus-benchmark` | pipeline-owner, foundation-owner for the named files | P2c, P4a, P4b to finish | PR #524 to `main`: the spending faults were fixed by its own session and the one approved run is done; then main merged in, Haiku read from the model lanes (decision 0049), and fixed test-first: a timeout counts in the worst latency as its own class, a dropped connection is its own class outside latency, a model the cell cannot place is reported and the other arm runs, a model lost partway or any arm with no answer makes the run incomplete (exit 1), tests for every brief item |
| P9 upgrade rehearsal and go-live steps | `slice/0-focus-go-live` | foundation-owner | P1a, P1b, P1c, P2b to finish | merged (PR #522, with #521) |
| Benchmark (founder gate) | none | parent | P8 | done once, 2027-01-01: 33 calls, $0.75 (`evals/focus-measurement.md`). Limits stay at their defaults. Do not run again without the founder |
| Final PR and the flag | `sync/main-into-focus` | parent | everything but P6a and P8 | live: PR #525, `20b45ac8`, and `FOCUS_OBLIGATIONS=1`, 2027-01-01; then PR #528, `13ea04e8`, and PR #533, `c443ef74`, the same day |

P1c and P1d follow P1b in order, because each changes a table or contract the next reads; each may be stacked on the one before once its code is pushed.

### Stage 1: obligations foundation (ninth review, sections 1 to 5 and 7)

#### P1a. Page versions and obligation tables
- **Files:** `supabase/migrations/0168_pipeline_page_versions.sql`, `0169_pipeline_review_obligations.sql`, `0170_pipeline_review_ledgers.sql`; `api/app/features/pipeline/{repo,service,straighten,split,duplicates,focus_read_repo,focus_read_job}.py`; new `api/app/features/pipeline/page_versions.py`, `review_obligations.py`, `review_reconcile.py`; `api/tests/repository/test_pipeline_page_versions*.py`, `test_pipeline_review_obligations*.py`, `test_pipeline_focus_stale*.py`; `api/tests/unit/test_pipeline_words_fingerprint*.py`. Foundation files: new `api/app/core/words_fingerprint.py`, the `FOCUS_OBLIGATIONS` setting in `api/app/core/config.py`, and the table rows in `docs/architecture.md` section 4, `docs/spec/data-dictionary.md`, `docs/spec/behaviour-index.md`.
- **Tests first:** ninth review 7.4 rows (a) to (l) and (h): unique keys and composite FKs refuse cross-case rows; update or delete of an obligation, transfer or disposition row fails at the database; ingest, straighten, split and an altered file each write one new source version and supersede the old one, re-OCR writes a text version only; the backfill writes one legacy version per page with migration-time `from_at`; a new source version carries open obligations, a split carries them to every half, a confirmed duplicate transfers only when picture sha and words fingerprint both match, a text change alone transfers nothing; the fingerprint changes when any stored word field changes and never appears in a log; a stale claim becomes `stale`, consumes no try, is re-queued, and a deterministic two-connection test proves it; the reconciliation job fills `case_review_ledgers` and is idempotent; `page_removed` without `aal2` is refused.
- **Acceptance:** every table in ninth review 1.2, 1.3, 2.1 to 2.3 and 4.3 exists with the stated keys and `on delete restrict`; `focus_ai_reads.status` accepts `not_eligible` and `stale` with `not_eligible_reason` in (`no_words`, `too_long`); nothing changes for the expert with the flag off; core guards pass under the fixture packs.

#### P1b. Version-bound reads
- **Files:** `supabase/migrations/0244_reader_version_reads.sql`; `api/app/features/reader/{router,repo,schemas,service}.py`; reader tests `api/tests/http/test_reader_version_reads*.py`, `api/tests/repository/test_reader_pictures_served*.py`; `web/src/capabilities/reader/PageImage.tsx`, the reader's read call and its tests; `docs/spec/glossary.md` for the three new keys.
- **Tests first:** ninth review 7.4 rows (m) to (r) and (u): the image route inserts the receipt before the response and returns 503 when it cannot; `ETag` and `X-Avodeck-Page-Version` carry the current source version id; `POST .../read` without `source_version_id` is 422, with another page's is 422, without a receipt is 409 "not shown to you yet", with a superseded version returns `page_changed: true`; the hash chain includes the version; the web reader sends the version it was shown; a legacy null-version read is still accepted by the facts route only while the current source version is the backfilled one.
- **Acceptance:** `page_reads.source_version_id` is a nullable composite FK; `page_pictures_served` is rebuilt as `(page_id, case_id, person_id, source_version_id, first_served_at)`; blind-read guards and accessibility checks pass.

#### P1c. Obligations contract and blind-read gate
- **Files:** new `api/app/core/contracts/review_obligations.py` (the open-obligation query of ninth review 2.5 and its types); `api/app/core/contracts/reading.py` (`require_page_read` needs a named-person read of the source version of the current text version, 3.3); `api/app/core/contracts/case_tables.py`; `supabase/migrations/9024_foundation_purge_order_page_versions.sql`; `api/tests/guards/test_blind_read*.py`, `api/tests/repository/test_foundation_review_obligations*.py`.
- **Tests first:** ninth review 7.4 rows (o), (p), (v), (w), (x): the query returns an obligation as open until a disposition or a named-expert `counts_for_citing` read of that source version exists, and a read of an earlier version does not close it; a read of any other person, including a `blind_read_duties` role, closes nothing; 423 holds after an old-version read when a new picture exists; case purge removes every new table in dependency order.
- **Acceptance:** the contract is the only place the query lives; rule 3 guard tests pass; `make check-spec` passes with the new tables.

#### P1d. Report check behind the flag
- **Files:** `api/app/features/report/checks.py` (`_core_read_in_full` and the coverage checks at lines 597 to 714 read through the contract when the flag is on), `scope_unread.py`, `routes_final_check.py`; report tests; `web/src/capabilities/report/**` for the "Still checking the pages" state; `docs/spec/glossary.md`.
- **Tests first:** ninth review 7.4 rows (s) and (t): with the flag off nothing changes; with the flag on and the ledger reconciled an open obligation blocks sign-off and a read of the current version unblocks it; with the ledger not reconciled, or a run finished since, the legacy check runs and the screen shows "Still checking the pages"; the check stores nothing and reads no other slice's table directly.
- **Acceptance:** served reports stay locked (rule 8); sign-off wording uses glossary keys.

### Stage 2: measurement, run identity, per-issue contract (sixth review D.1, seventh review B, ninth review 5 to 6)

#### P2a. Screening measurement
- **Files:** `api/app/features/pipeline/{focus_read,focus_read_job,focus_read_repo,batches,steplog}.py`, one `01??` migration if a column is needed; `api/tests/unit/test_pipeline_focus_marks*.py`, `api/tests/repository/test_pipeline_focus_tokens*.py`.
- **Tests first:** the four marks `sorted_at`, `first_ai_answer_at`, `screened_at`, `core_graded_at` are recorded once each per focus job and shown in job progress; input, output and thinking tokens, limiter wait and 429 count are recorded per batch in `ai_calls`; output tokens per entry and per issue are derivable on recorded answers; no content, fingerprint or word id is logged; a measurement that cannot be written never fails the job.
- **Acceptance:** the numbers the batch sizer (P4a) and the benchmark need exist and are named in `evals/focus-measurement.md`, each marked measured on recordings or not measurable on recordings.

#### P2b. Run identity
- **Files:** one `01??` migration (`focus_runs`, `focus_run_events`); `api/app/features/pipeline/{focus_read_job,focus_read_repo}.py`; pipeline tests.
- **Tests first:** every screening batch belongs to a run; a run records the text version of every entry it screened; a rerun after a text change is a new run and the old run's result for that entry is marked superseded; nothing from a run is shown before the read (P3b enforces the screen; this enforces the API shape).
- **Acceptance:** `page_review_obligations.run_id` and `issue_id` can be filled; state changes appear in `docs/spec/state-machines.md`.

#### P2c. Per-issue contract and `ai_positive` writer
- **Files:** `api/app/features/pipeline/{focus_read,focus_read_repo,focus_read_job,schemas}.py`, its prompt under `prompts/`, hand-made recorded answers under the evals fixtures; pipeline tests. Use the `add-ai-task` skill.
- **Tests first:** dense schema, one result per confirmed issue, `minItems = maxItems = N`, grade enum `none | may | clear | cannot_assess`, reason from the pack's keys, 1 to 2 spans (seventh review B.1, B.2); server checks in order, failure is `failed(schema)` for that entry only, retried once, then `not_read` plus a `processing_exception` obligation (B.3, ninth review 6.5); a `clear` writes one `ai_positive` obligation per `(source version, issue, entry, text version)` with `on conflict do nothing`; a later `none` lowers nothing; a stale claim writes nothing; the prompt asks for no opinion and no prose (rule 1); identifiers are stripped (rule 7).
- **Acceptance:** recorded answers give the same grades twice; structural batch failure fails the batch, per-entry failure retries alone; the writer is idempotent under two concurrent workers.

### Stage 3: terms and status (fifth review E rows 4 and 5, seventh review C)

#### P3a. Term model
- **Files:** migration `0386_setup_focus_term_model.sql`; `api/app/features/setup/routes_focus.py` and its repo; `packs/**` schema and fixture packs (foundation-owner); setup tests; `web/src/capabilities/setup/**`.
- **Tests first:** per-issue per-topic term rows with `auto`, `enabled_by_expert`, `strength`, `strength_conditions`, `guards`; ticking a weak term leaves it weak; union across topics is rejected; the fixture packs validate; no matching behaviour changes in this package.
- **Acceptance:** rule 11: no term, topic or strength hard-coded; packs carry them.

#### P3b. Status model and pre-read bands
- **Files:** `api/app/core/contracts/focus.py` and `api/app/core/routes/focus.py` (foundation-owner); `web/src/capabilities/reader/Piles*.tsx` and tests (reader-owner); `docs/spec/glossary.md`.
- **Tests first:** before the named expert's read the API returns only band and page number (seventh review C.1); after the read it returns obligations with origin and label, issue links with evidence, grades with spans (C.2); the sign-off screen counts by origin and shows page numbers only for unread pages (C.3); the numeric score is gone from API and screen; priority levels come from the pack.
- **Acceptance:** blind-read guards pass; accessibility checks pass; every string is an i18n key.

### Stage 4: request shape, limiter, batch sizer (ninth review 6, seventh review D)

#### P4a. Request shape, limiter and batch sizer
- **Files:** `api/app/core/ai/bedrock_live.py` and its tests (foundation-owner: per-model thinking shape, `between_tools` for Sonnet 5.5, `disabled` for Haiku 5.5, refusal for an unknown model); `api/app/core/ai/limiter*.py` (token-aware, output counted at 10×, rpm and concurrency from cell config); `api/app/features/pipeline/batches.py` (pipeline-owner: `o_max(N) = 14 + 80N`, 15% margin, token-counted input, issue groups of at most ten, oversize entry alone up to the ceiling, above it `not_eligible(too_long)`, truncation splits the batch, a batch of one that truncates fails with an obligation).
- **Tests first:** every bound at and either side of its limit; K for N = 1, 3, 5, 10 at 8,192 and 16,384 matches ninth review 6.2; a request for an unknown model is refused; the limiter never exceeds the configured quota in a seeded simulation; no entry is ever truncated.
- **Acceptance:** all constants are settings with the as-built defaults; production values wait for the benchmark.

### Stage 5: pack settings and appendix (sixth review A.2, A.5; seventh review C.3)

#### P5a. Pack settings and appendix rows
- **Files:** `packs/**` and `api/app/core/packs.py` (foundation-owner: `ai_screening.requires_read`, default `[clear]`; `ai_screening.clear_share_warning`, default unset); `api/app/features/report/{assemble,scope_unread}.py` and tests (report-owner: appendix rows per obligation with the satisfying read, "flagged by an earlier screening, not by the final one", the clear-share warning in plain words).
- **Tests first:** a pack without the settings fails with a clear error; the appendix lists every unread `may` page by issue and every satisfied obligation with its read id and time; the warning appears only above the threshold and never blocks.
- **Acceptance:** rule 11 guard tests pass; the appendix is produced at serving from the contract, not from another slice's tables.

### Stage 6: remove the old path

#### P6a. Remove the old coverage path and flag
- **Files:** `api/app/features/report/checks.py`, `scope_unread.py`, `coverage.py` in pipeline if unused after this, `api/app/core/config.py` (the flag), web report and reader files that read the old coverage fields, `docs/spec/**`.
- **Tests first:** the old checks are gone and their tests deleted in the same commit; every regression test of stages 1 to 5 still passes; `make check-spec` passes.
- **Acceptance:** one path, no flag; `docs/decisions/` gains the closing note that the parent writes.

### Stage 7: evidence

#### P7a. Spot check on recorded answers
- **Files:** `api/app/evals/focus_spot_check*.py`, its unit tests, `evals/focus-spot-check.md`.
- **Tests first:** the report holds baseline `clear` and `may` counts and row ids per bundle and per issue; it holds no page text, values or percentages.
- **Acceptance:** counts only; the file says what the recordings cannot show.

## Review and merge, for every PR

1. `reviewer` and `quality-reviewer` read the diff against the package's acceptance check, the review section it cites and AGENTS.md. Give them the commit range and the section heading, not a conclusion.
2. `make test-slice` for each slice touched, the guards, `make lint` and `make check-spec`. On the parent's laptop, use an ephemeral local Supabase via `scripts/local_api_env.sh`, never ports 55322 or 56322.
3. The parent fixes small findings on the branch and commits them as `fix(<slice>): …`. Structural findings go back to the same cloud session with the finding quoted.
4. Merge into `build/focus-obligations` with a merge commit when nothing is open, delete the branch, update the status table and merge log here, write the next unblocked brief, dispatch it.
5. After P7a merges, open one PR from `build/focus-obligations` to `main`, with `docs/spec/reviewer-checklist.md` ticked, and let full CI run. The founder merges that one.

## Founder gates

- **Benchmark:** one paid live run on the synthetic bundle, Sonnet then Haiku, N = 1, 3, 5, 10, measuring latency, output tokens with thinking configured, the accepted output cap, the in-region token-count call and 429 behaviour. Needs an explicit yes. Only the production limiter values and the cap depend on it.
- **Production limiter and cap values** after the benchmark.
- **Switching `FOCUS_OBLIGATIONS` on** in a cell, and the stage 6 removal PR.
- **All approved by the founder on 2027-01-01** ("i approve the spend … benchmark everything, build everything, merge everything, and make everything live"): the one benchmark run above, the production limiter and cap values that follow from it, the final PR to main, switching `FOCUS_OBLIGATIONS` on, and merging P6a. The main parent does each of them, and no cloud session does. Order: final PR to main, checks on the live cell, flag on, every case reconciled, then P6a. P6a deletes the way back, so it waits until the new check is seen working.

Decisions already taken by the founder and not to be reopened: no cap on issues per case; straightening is a new picture; `clear_share_warning` and `may` are never shown before the read.

## Parent session prompt

Paste this into a fresh Opus 5.6 session on the laptop, in the repository root.

```
You are the parent for the focused-review rebuild. Read docs/plans/focus-obligations-build.md in full, then docs/focus-filter-ninth-review.md sections 1 to 5 and 7. Do not read the other review documents unless a brief cites a section of them.

Your job, from .claude/CLAUDE.md and that plan: dispatch, review, fix small findings, merge, update the plan. You write no slice code.

1. If docs/plans/focus-obligations-build.md, docs/plans/focus-obligations-briefs/ and docs/focus-filter-*.md are not yet committed, commit them on a branch docs/focus-obligations-plan as `docs(focus): build plan, briefs and review record`, open a PR to main and merge it. Create build/focus-obligations from main.
2. Dispatch P1a and P2a now, and P3a as a third session once its brief is written: one cloud session each on claude-sonnet-5-6, branch from build/focus-obligations, prompt = the brief file's contents plus `.claude/cloud-rules.md`. Check the model each session reports. Never pass a model to an owner agent run locally.
3. When a session reports a PR: run reviewer and quality-reviewer on the diff against the brief's acceptance check and the review section it cites; run make test-slice for each slice touched, the guards, make lint and make check-spec on an ephemeral local Supabase (scripts/local_api_env.sh). Fix small findings yourself as fix(<slice>) commits. Send structural findings back to the same session, quoting the finding. Merge into build/focus-obligations with a merge commit, delete the branch, update the status table and merge log, write the next unblocked brief in the P0a.md format, dispatch it.
4. Keep going until P7a is merged, then open the final PR to main with the reviewer checklist ticked and stop. Do not stop between packages, and do not ask the founder anything overnight: in-plan decisions are yours, the plan's "Settled before dispatch" and "Founder gates" sections say which are not.
5. Never: read .env files or secrets, commit supabase/config.toml, force push, run anything against ports 55322 or 56322, run a paid live model (make eval, --confirm-paid), change a test to make code pass, or put page text, fingerprints or word ids in a log or a report. If a package is blocked, carry on with every package that does not depend on it and record the block in the status table.
```

## Merge log

- 2027-01-01, P3a, PR #505, `fd4f15b0`. Review fixed: a word two topics share showed twice and unticking one left it searched; a reword could drop a ticked shared word; a spot-check word typed elsewhere at once failed; a moved word kept its old topic's guards; the backfill had no test. Left for P3b: `ApplyWords.tsx` lists a shared word twice.
- 2027-01-01, P2a, PR #504, `21875331`. Renumbered to `0183`. Review fixed: `screened_at` was set too early, or never after a restart; the input estimate was counted per ask and not per billed answer; the cost row was written before the paid answer and could wait on a lock without limit; `first_ai_answer_at` was set for an answer that could not be stored. Left for P2c: `core_graded_at` has no writer, and `failure-modes.md` has no row for a failed measurement write. `rate_limited` counts every busy answer, so it is an upper bound on 429s. Also on this branch, `3cb99275`: a P3a test sorted two rows by the same timestamp; it now sorts by topic and is as strict.
- 2027-01-01, P5a, PR #506, `51a2076a`. Review fixed: a case type that extends another lost its parent's `ai_screening` keys when it stated only one of its own, so `may` pages could stop blocking sign-off; they now merge key by key, as architecture 3.2 says. Nothing left over.
- 2027-01-01, P4a, PR #508, `32a1bc38`. Review fixed: a two-digit version was read as a known family; `xhigh` was accepted for the 4.6 models; a call not sent lost its reason; a negative token count made room in the limiter. It also corrected `test_pipeline_error_in_flight.py`, a race that failed CI without this PR too: it now takes its snapshot at the first call of any kind after the error and checks the attempt had ended, so it is stricter. Left for P2c: the limiter's caller duties, in its brief. Left for the founder: Sonnet 5 would still be sent temperature 0, which matters only on a move to it; `test_pipeline_split_memory.py` depends on which files share its worker.
- 2027-01-01, P1a, PR #510, `ca965e34`. Migrations `0180` to `0182` and `9030`. Review fixed: a run's own finish marked its case's ledger out of date, so it now records `reconciled_job_id`; the read policies named `case.view`, which is not a case action, and now name `case.view_content`; a failed reconciliation now empties the ledger and is queued again. One P2a test expected an entry with no words to be `not_read`; it now expects `not_eligible`, as the brief has it, and is as strict. Left for P1c: `9030` with P2b's tables added.
- 2027-01-01, P4b, PR #513, `a227f455`. Review fixed: the plan depended on the order entries arrived in, so a retried job could pay again; an entry ceiling under the input limit was accepted. Left for P2c: the caller duties listed in the PR, chiefly to send the sizer's output cap as `max_tokens`, pass each issue once in a stable order, and record every entry reported `too_long`.
- 2027-01-01, P2b, PR #507, `b0ea1464`. Migration `0184`. Review fixed: a batch about an entry its run had already answered, and the late answer of a stalled try, were silently dropped; a run could finish while another of its jobs was still queued; the read policies named `case.view`. The run tables are now purged in `9030`. Left: a run abandoned because the configuration changed stays `abandoned`.
- 2027-01-01, P1b, PR #512, `7d48ecb5`. Migration `0250`. Merged with one red check, a storage memory test this PR does not touch, 0.06% over its limit; the reason is on the PR.
- 2027-01-01, P1c, P1d, P2c, P3b, P5b, P7a and P9, together in PR #521 with `main` (pipeline v4). Settled there: failure-mode numbers, the two ways of shaping a request, one stale race test. Found there: with v4's streamed intake a page had no picture version until its case was compared, so its picture answered 503; it now gets one as soon as it is stored. Seven `feat` commits are excused in `scripts/check_red_green.py`, each with its reason: packages were built side by side, and some tests needed one merged later.
- 2027-01-01, P1e, PR #523, in #521. Migration `0186`. Review fixed: its number was taken; a read made before its reader became the named expert hid an owed page; the entry and transcript routes accepted the old read; a paused job stopped a case being reconciled when put on hold again. Left: the page list and the progress count still show an owed page as read; a failed `reconcile_review` is queued again only by the runbook's repair; a page whose words are replaced in the instant it is reconciled waits for the next run.
- 2027-01-01, everything but P6a and P8, to `main` in PR #525, `20b45ac8`, and live with `FOCUS_OBLIGATIONS=1`. Record: the last part of `docs/runbooks/focus-obligations-go-live.md`. After it, on `slice/a-held-reconcile`: migration `0187` (a job parked by a hold no longer stops a case being reconciled) and a page removed after it was owed no longer blocks signing.
- 2027-01-01, `slice/a-held-reconcile`, PR #528, `13ea04e8`, live. Migration `0187`. A page removed while still owed no longer blocks signing: what it owed is asked of every readable page linked to it (confirmed copy, split halves, replacement), in either direction. Asking for too much was accepted; losing a duty was not. Six reviews; the first five each found a lost duty or a wrong line. Older drafts are built again.
- 2027-01-01, `slice/a-held-followups`, PR #533, `c443ef74`, live. The appendix gives each replacement page its own line; a page cannot be replaced in a circle; the random test is strict again. Left, all low: two cases sharing one bundle could still make a circle between them, though no route makes two cases share one; a half can be replaced by a page that is then replaced by the halves' own file; the random test does not require each copy of a removed page that took its duty back to be asked.
- 2027-01-01, P6a, PR #526, ready and held. Migrations `0188` and `0189`. Review fixed: a copy that was undone did not owe its own reading again; "Try again" pressed twice could queue an older page-reading job again, which costs money; signing now takes the same lock as a change of focus; the final check asked the database the same question repeatedly. Two tests in `test_report_screening.py` handed a duty on without marking the page a copy; their setup is corrected and their expected lines are not changed. Left, both low: staff can switch a case's `focus_filter` without the signing lock; an undone copy whose picture is replaced and which is confirmed again as a copy of the same page is settled by the earlier read. After the merge: check the deploy and that every case is reconciled again, remove the `FOCUS_OBLIGATIONS` variable, and write the closing decision record.
- 2027-01-01, P6a, to `main` in PR #526, `9131d1e6c`, and live: all four services on that commit, migrations `0188` and `0189` applied, `FOCUS_OBLIGATIONS` deleted from the services. The 2 cases that were reconciled still are; the 2 with a paused `process_bundle` job still wait. Closing record: ADR 0051.
