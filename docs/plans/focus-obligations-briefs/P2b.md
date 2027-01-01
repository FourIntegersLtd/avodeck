# P2b. Run identity

Branch `slice/a-focus-runs`, created from `origin/slice/a-page-versions` (P1a, still in review: this package is stacked on it). Act as pipeline-owner (`.claude/agents/pipeline-owner.md`).

## Goal
Every AI screening batch belongs to one immutable run that says exactly what was asked, with what, over which words. A later run supersedes an earlier answer and never overwrites it.

## Read first
- `docs/plans/focus-obligations-build.md`: "Settled before dispatch" and "P2b".
- `docs/focus-filter-fifth-review.md` C.4 (the run record), `docs/focus-filter-fourth-review.md` D.6 (its fields), `docs/focus-filter-ninth-review.md` 2.1 (`run_id`, `issue_id`) and 5. Where they differ, the later round wins, and the plan wins over all.
- `api/app/features/pipeline/{focus_read_job,focus_read_repo}.py` and migration `0164_pipeline_focus_ai_read_claims.sql`.

## Know this before you start
- P1a's migrations will be renumbered to `0180` to `0182` when it merges. Refer to its tables, never to its file numbers. P2a takes `0183`. Yours is `0184_pipeline_focus_runs.sql`.
- P2a (`origin/slice/a-focus-marks`) edits the same two files and will probably merge first. Read its diff now and keep your edits small and apart from its lines.
- Per-issue answers and the `ai_positive` writer are P2c. You add the identity they need, not the contract.
- No patient text, fingerprint or word id in an event, a log or an error.
- A run's configuration is immutable and its events are append-only. Status is computed from events, never stored.

## Files you may change
- new `supabase/migrations/0184_pipeline_focus_runs.sql` and its down file
- new `api/app/features/pipeline/focus_runs.py`; `focus_read_job.py`, `focus_read_repo.py` only where a batch, claim or result must carry its run
- new `api/tests/repository/test_pipeline_focus_runs*.py`, `api/tests/unit/test_pipeline_focus_runs*.py`
- `docs/architecture.md` section 4, `docs/spec/data-dictionary.md`, `docs/spec/behaviour-index.md`, `docs/spec/state-machines.md`: only the rows this adds

## Build
1. **`focus_runs`:** case, focus version, resolved model id as `ai_calls` records it, prompt version and hash, identifier-stripping version, pack keys and versions, output cap and batch settings, code version, started at. Update and delete raise. Leave out a field that does not exist in the code, and say so in the PR.
2. **`focus_run_events`:** append-only: batch dispatched, batch answered, entry state changed, run finished, each with ids and counts only.
3. **Results.** Each stored result carries its run and the text version it screened. An entry screened again after a text change is a new result in a new run; the old one stays and is marked superseded by a row or a pointer, never by changing its answer.
4. Composite keys keep every row in its case. RLS and grants follow P1a's tables.
5. `page_review_obligations.run_id` gains its foreign key if P1a left it plain, `on delete restrict`.
6. A retry of the same job continues its run. A configuration change starts a new one.

## Tests to write first
- every batch belongs to a run, and a resumed job keeps the same run
- a run records the text version of every entry it screened
- a rerun after a text change is a new run, the old result is superseded and still readable
- a changed model, prompt or pack version starts a new run; an unchanged one does not
- update or delete of a run or event raises; a row of another case is refused by the key
- status computed from events is right for running, finished, finished with entries not read, and abandoned
- two workers on one case open one run
- no event or log line holds page text, a fingerprint or a word id

## Acceptance check
`page_review_obligations.run_id` and `issue_id` can be filled by P2c with no further migration. No endpoint shows anything from a run. `make test-slice S=pipeline`, `make test-core`, the guards, `make lint` and `make check-spec` pass.

## AGENTS.md rules that matter most here
2, 5 (model ids from config), 6, 9, 11.

## Rules for this session
- Work only on the branch named above. Use the `tdd-feature` skill, and `add-migration` if you write one.
- **Test first.** Write the tests, run them, see them fail for the right reason, commit as `test(pipeline): …`. Then the smallest code that passes, as `feat(pipeline): …`. Never edit a test to make it pass. If a test looks wrong, say why in the PR.
- Recorded or hand-made answers only. Never run `make eval` or pass `--confirm-paid`.
- Never read `.env` files or secrets, commit `supabase/config.toml`, force push, or run tests against ports 55322 or 56322. Start Supabase from a scratch copy of `supabase/` whose ports you have changed, then follow `scripts/local_api_env.sh`.
- Other packages are being built at the same time. Before you open the PR, and again if the build branch moves, merge `origin/build/focus-obligations` into your branch and rerun the checks. Never rebase a pushed branch.
- Run long checks in the foreground. Do not end your turn while a check is running or before the PR is open.
- Do not merge. Push, open a PR to `build/focus-obligations` with `docs/spec/reviewer-checklist.md` copied in and ticked, and report its number. A separate review session reviews and merges it.
- If something cannot be done as written, do the rest and say exactly what is missing in the PR. Never report a number you did not measure.
