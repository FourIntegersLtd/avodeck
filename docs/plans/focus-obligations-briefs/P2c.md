# P2c. Per-issue contract and the `ai_positive` writer

Branch `slice/a-issue-contract`, created from `origin/build/focus-obligations` once P1c, P2a, P2b, P4a and P4b are on it, or from the stacked branch the dispatch prompt names. Act as pipeline-owner (`.claude/agents/pipeline-owner.md`).

## Goal
The screening answers every confirmed issue for every entry, and each `clear` becomes a page the named expert must read. No failure is ever stored as "no link".

## Read first
- `docs/plans/focus-obligations-build.md`: "Settled before dispatch", "P2c" and "P4a".
- `docs/focus-filter-seventh-review.md`: B.1 to B.3 and D.4.
- `docs/focus-filter-ninth-review.md`: 2.1, 5, 6.1 to 6.5, and 7.4 rows (l), (y) and (z). The ninth round wins where they differ.
- `api/app/features/pipeline/{focus_read,focus_read_job,focus_read_repo,focus_runs}.py`, the batch sizer (P4b), the request shape and limiter (P4a), and the pack's `ai_screening` settings if P5a has merged.
- `.claude/skills/add-ai-task/SKILL.md`.

## Know this before you start
- Refer to tables, never to migration numbers. `0185` is yours, only if a column or constraint is really missing.
- The sizer and limiter are built but not wired. You wire them, with their as-built defaults. Production values are a founder gate.
- The limiter (P4a, merged) asks four things of its caller: keep one queue and offer its head until it is admitted, because calls offered past a waiting one can hold it back for ever; close every reservation with `charge`, a cancelled call's too; estimate input tokens high, because a call that bills more than its estimate can pass the quota; and remember the direct API client ignores `thinking` and never sets `timed_out`. Each of the first three has a test.
- Which grades require a read comes from the pack (`ai_screening.requires_read`, default `[clear]`). If P5a has not merged, keep the default in one place and say so in the PR.
- The writer, not a reader, decides staleness: an answer about words that have changed writes no result and no obligation.
- Nothing here is shown to anyone. The screens are P3b.
- P2a (merged) left two things for you. `focus_job_marks.core_graded_at` has a column and no writer: write it when every core entry of the run has a final grade or failure, by the same rule as `screened_at`. `docs/spec/failure-modes.md` has no row for a measurement write that fails: the job carries on and logs the error class only; add the row and name its test.

## Files you may change
- `api/app/features/pipeline/{focus_read,focus_read_repo,focus_read_job,focus_runs,schemas}.py`, the sizer only to call it, and the task's prompt
- `supabase/migrations/0185_pipeline_focus_issue_results.sql` and its down file, only if needed
- hand-made answers under `api/tests/fixtures/`, `api/tests/**/test_pipeline_focus*`, `api/tests/support/focus*.py`
- `docs/architecture.md`, `docs/spec/{data-dictionary,behaviour-index,state-machines,failure-modes}.md`: only the rows this changes

## Build
1. **Answer shape.** One result per confirmed issue, in this form:
   `{"entry":"e7","issue_results":[{"issue":"i1","grade":"none"},{"issue":"i2","grade":"clear","reason":"<pack key>","spans":[{"from":"p12w40","to":"p12w52"}]},{"issue":"i3","grade":"cannot_assess"}]}`.
   `minItems = maxItems = N`; grades `none | may | clear | cannot_assess`; `reason` is a key of the pack's `focus_raise_reasons`; one or two spans. Use `oneOf` branches per grade, not `if/then`.
2. **Issue groups.** At most ten issues a request. An entry is `screened` only when every group has answered for it.
3. **Server checks,** in the order of B.3, for each entry. The server expands each span to `supporting_word_ids` and records `assessed_word_ids`. More than 40 words fails the entry.
4. **Failure.** A structural failure fails the batch, which is retried once. A failure of one entry fails that entry only; the others are stored, and it is retried alone once. After that it is `not_read` with a `processing_exception` obligation for its page. `cannot_assess` left at the end of the run also adds one.
5. **Truncation.** A `max_tokens` stop or an unparseable answer makes the unstored entries `not_returned`, splits the batch and sends each half once. A batch of one that truncates fails, with an obligation. None of these ever yields `none`.
6. **Obligation writer.** In the `store_batch` transaction, each grade that requires a read writes one `ai_positive` obligation for its source version, issue, entry and text version, `on conflict do nothing`. A later `none` lowers nothing.
7. **Prompt.** New prompt version. It asks for grades, keys and word ids only. Entry text goes through `pii.py` first.

## Tests to write first
- the schema for N = 1, 3 and 10: too few results, too many, an unknown issue, a repeated issue, a grade with and without its reason and spans
- each check of B.3 fails only its own entry, and the rest of the batch is stored
- a span that is reversed, crosses entries, names an unknown word, or covers 40 and then 41 words
- eleven issues: two groups, and not `screened` until both have answered
- structural failure, entry failure, truncation and a batch of one, each to its end state and its obligation
- two workers storing the same answer write one obligation
- a stale claim writes no result and no obligation; a later `none` leaves the earlier obligation open
- the prompt asks for no opinion and no prose; identifiers are gone from the request
- no log, event or error holds page text, a fingerprint or a word id

## Acceptance check
The same recorded answers give the same grades twice. Ninth review 7.4 (l), (y) and (z) pass. `make test-slice S=pipeline`, `make test-core`, the guards, `make lint` and `make check-spec` pass.

## AGENTS.md rules that matter most here
1, 2, 5, 6, 7, 11.

## Rules for this session
- Work only on the branch named above. Use the `tdd-feature` skill, and `add-migration` if you write one.
- **Test first.** Write the tests, run them, see them fail for the right reason, commit as `test(pipeline): …`. Then the smallest code that passes, as `feat(pipeline): …`. Never edit a test to make it pass. If a test looks wrong, say why in the PR.
- Recorded or hand-made answers only. Never run `make eval` or pass `--confirm-paid`.
- Never read `.env` files or secrets, commit `supabase/config.toml`, force push, or run tests against ports 55322 or 56322. Start Supabase from a scratch copy of `supabase/` whose ports you have changed, then follow `scripts/local_api_env.sh`.
- Other packages are being built at the same time. Before you open the PR, and again if the build branch moves, merge `origin/build/focus-obligations` into your branch and rerun the checks. Never rebase a pushed branch.
- Run long checks in the foreground. Do not end your turn while a check is running or before the PR is open.
- Do not merge. Push, open a PR to `build/focus-obligations` with `docs/spec/reviewer-checklist.md` copied in and ticked, and report its number. A separate review session reviews and merges it.
- If something cannot be done as written, do the rest and say exactly what is missing in the PR. Never report a number you did not measure.
